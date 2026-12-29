"""End-to-end tests for the chat pages using Playwright.

These tests serve the shell and the chat app together (``running_workspace``: two threaded
Werkzeug servers over a registry holding the chat row at the chat's own URL, with mocked agent
discovery behind the chat), then use Playwright to open a chat from the desktop shell exactly as
a user would (the launcher's New Chat tile, a link into the workspace, the agent's open op) and
assert on the chat page inside its frame: the desktop frames the chat root, and the root frames
the chat. The shell's own behaviour is the shell package's suite; what is tested here is the chat
document.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Mapping
from collections.abc import Sequence
from contextlib import AbstractContextManager
from contextlib import contextmanager
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any
from typing import Final
from uuid import uuid4

import pytest
from app_manifest.manifest import load_manifest
from app_manifest.registry_location import registry_path
from app_manifest.user_apps import has_user_built_app
from flask import Flask
from getting_started.main import DEFAULT_STATIC_DIRECTORY as GETTING_STARTED_STATIC_DIRECTORY
from getting_started.pages import build_pages_app as build_getting_started_app
from getting_started.template_catalog import build_template_catalog_store
from getting_started.testing import FakeTemplateCatalogFetcher
from getting_started.testing import catalog_document
from getting_started.testing import catalog_template_document
from onboarding_activity.markers import Marker
from onboarding_activity.markers import mark
from onboarding_checklist.items import read_checklist_items
from onboarding_checklist.server import STATIC_DIR as CHECKLIST_STATIC_DIRECTORY
from onboarding_checklist.server import create_app as create_checklist_app
from playwright.sync_api import Dialog
from playwright.sync_api import Frame
from playwright.sync_api import FrameLocator
from playwright.sync_api import Locator
from playwright.sync_api import Page
from playwright.sync_api import Route
from playwright.sync_api import ViewportSize
from playwright.sync_api import expect
from workspace_layout.primitives import ParticipantKey

from imbue.chat.accounts import SIGNED_IN_AT_FILENAME
from imbue.chat.accounts import account_dir
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import delete_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.accounts import read_index
from imbue.chat.activity_state import ActivityState
from imbue.chat.agent_discovery import MngrMessenger
from imbue.chat.authors import new_author_annotation
from imbue.chat.auto_open import chat_root_path
from imbue.chat.build_app_request import BUILD_APP_REQUEST_BLOCK
from imbue.chat.build_app_request import BUILD_APP_REQUEST_TEXT
from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceStarted
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.first_run import finish_provider_step
from imbue.chat.first_run_tree import FirstConversationState
from imbue.chat.first_run_tree import FirstRunTreeStep
from imbue.chat.first_run_tree import START_DESCRIBE_LABEL
from imbue.chat.first_run_tree import START_LEARN_LABEL
from imbue.chat.first_run_tree import START_SHOWCASE_LABEL
from imbue.chat.first_run_tree import write_first_run_tree
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.lanes import LANES
from imbue.chat.harnesses.message_display import ACCOUNT_SWITCH_NOTE_TAG
from imbue.chat.harnesses.mock_one_shot_test import ScriptedOneShotCompletion
from imbue.chat.harnesses.registry import get_model_state_path
from imbue.chat.main import install_suggestion_generator
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.models import ChatSnapshot
from imbue.chat.primitives import CHAT_APP_NAME
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatKey
from imbue.chat.suggestions import ChatSuggestions
from imbue.chat.suggestions import Suggestion
from imbue.chat.suggestions import SuggestionSource
from imbue.chat.testing import FAKE_MNGR_CLAUDE_CONFIG_DIR_ENV
from imbue.chat.testing import FIXTURE_AGENT_ID
from imbue.chat.testing import FIXTURE_SESSION_ID
from imbue.chat.testing import HookedSendMngrMessenger
from imbue.chat.testing import InlineExecutor
from imbue.chat.testing import RecordingMngrMessenger
from imbue.chat.testing import RunningWorkspace
from imbue.chat.testing import SessionWritingMngrMessenger
from imbue.chat.testing import SummaryWritingMngrMessenger
from imbue.chat.testing import assistant_record
from imbue.chat.testing import bash_call_record
from imbue.chat.testing import get_json
from imbue.chat.testing import is_chat_frontend_built
from imbue.chat.testing import is_e2e_browser_installed
from imbue.chat.testing import put_stand_in_pi_on_path
from imbue.chat.testing import remove_background_task_marker
from imbue.chat.testing import running_workspace
from imbue.chat.testing import scripted_send_mngr_messenger
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import tool_result_record
from imbue.chat.testing import user_record
from imbue.chat.testing import wait_until_true
from imbue.chat.testing import write_background_task_marker
from imbue.mngr.errors import SendFailureKind
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.app_context import DEFAULT_STATIC_DIRECTORY as SHELL_STATIC_DIRECTORY
from imbue.system_interface.shell.desktops import DEFAULT_DESKTOP_NAME
from imbue.system_interface.shell.desktops import slugify_desktop_name
from imbue.system_interface.shell.onboarding_facts import LOG_OWNER_ARRIVAL_FILENAME
from imbue.system_interface.shell.state import CLIENT_ACTIVITY_EVENTS_PATH
from imbue.system_interface.shell.testing import files_registry_row
from imbue.system_interface.shell.testing import message_handling_app
from imbue.system_interface.shell.testing import registry_row_toml
from imbue.system_interface.shell.testing import running_files
from imbue.system_interface.shell.tour import OFFER_TOUR_FILENAME
from imbue.system_interface.testing import serve_app


def _playwright_browsers_installed() -> bool:
    """Check whether a launchable browser is present (Fortress or Playwright's cache)."""
    return is_e2e_browser_installed()


def _frontends_built() -> bool:
    """Whether both bundles exist: the chat page (``static/chat.html``) and the shell that frames it."""
    return is_chat_frontend_built() and (SHELL_STATIC_DIRECTORY / "index.html").is_file()


pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not _playwright_browsers_installed(), reason="Playwright browsers not installed"),
    pytest.mark.skipif(
        not _frontends_built(),
        reason="The chat or shell frontend is not built (run `npm run build` in system/); skipping e2e.",
    ),
]

_TRIGGER_TIMEOUT_MS = 20000

# imbue/chat/test_e2e.py -> the template's root.
_TEMPLATE_ROOT = Path(__file__).resolve().parents[5]

# The default desktop every shell starts with, where the chat's seeded shortcut and every window here live.
_HOME_DESKTOP_ID = slugify_desktop_name(DEFAULT_DESKTOP_NAME)
# The chat root's path with the fixture chat selected: what a link, and the agent's auto-open, open.
_FIXTURE_ROOT_PATH = chat_root_path(ChatId(FIXTURE_AGENT_ID))
# A second agent beside the fixture's, for the flows that need a choice of chats.
_SECOND_AGENT_ID = "agent-5e2e5e2e5e2e5e2e5e2e5e2e5e2e5e2e"
# The request for help connecting data the chat sends its agent (``CONNECT_DATA_REQUEST_TEXT`` in onboarding_pointers).
_CONNECT_DATA_REQUEST_TEXT = "Can you help me connect my data?"
# What the agent is handed for "Build an app", the checklist's or the chat's own: the block that asks for the
# scripted reply, then the request's words.
_BUILD_APP_DELIVERY = f"{BUILD_APP_REQUEST_BLOCK}{BUILD_APP_REQUEST_TEXT}"


def _chat_root(page: Page) -> FrameLocator:
    """The chat app's root document: the live page of the chat window the desktop shows (a window held on
    another desktop keeps its page, hidden)."""
    return page.frame_locator("iframe[data-live-page]:visible").first


def _chat(page: Page, agent_id: str | None = FIXTURE_AGENT_ID) -> FrameLocator:
    """The chat's page: the inner frame the chat root shows for ``agent_id`` (the shown one when None).

    Every chat assertion goes through it: the shell document holds no chat markup, only the chat
    root's frame, and the root holds one inner frame per chat it has shown.
    """
    inner = (
        f'iframe.chat-root-frame[data-chat-id="{agent_id}"]'
        if agent_id is not None
        else "iframe.chat-root-frame:not([hidden])"
    )
    return _chat_root(page).frame_locator(inner)


def _chat_frame(page: Page, agent_id: str = FIXTURE_AGENT_ID) -> Frame:
    """The chat page's own frame, for the evaluate and wait calls that need its document.

    Polled: the frame is created when the root shows the chat and loads a beat later.
    """
    for _ in range(150):
        for frame in page.frames:
            if frame.url.rstrip("/").endswith(f"/{agent_id}"):
                return frame
        page.wait_for_timeout(100)
    raise TimeoutError(f"the chat page for {agent_id} never loaded in a frame")


def _running_e2e_server(
    tmp_path: Path,
    session_events: list[dict[str, Any]] | None = None,
    is_account_signed_in: bool = True,
    additional_agents: Sequence[tuple[str, str]] = (),
    background_tasks_root: Path | None = None,
    extra_rows: Sequence[str] = (),
    messenger: MngrMessenger | None = None,
) -> AbstractContextManager[RunningWorkspace]:
    """The two-server workspace, the shell and the chat each on a free port of their own."""
    return running_workspace(
        tmp_path,
        session_events=session_events,
        additional_agents=additional_agents,
        is_account_signed_in=is_account_signed_in,
        background_tasks_root=background_tasks_root,
        extra_rows=extra_rows,
        messenger=messenger,
    )


@pytest.fixture
def e2e_server(tmp_path: Path) -> Generator[RunningWorkspace, None, None]:
    """Start the shell and the chat with the fixture agent."""
    with _running_e2e_server(tmp_path) as server:
        yield server


def _desktops(server: RunningWorkspace) -> list[dict[str, Any]]:
    return list(get_json(f"{server.shell_url}/api/desktops")["desktops"])


def _chat_windows(server: RunningWorkspace, desktop_id: str = _HOME_DESKTOP_ID) -> list[dict[str, Any]]:
    """The chat app's windows on a desktop, off the shell's API."""
    desktop = next(candidate for candidate in _desktops(server) if candidate["id"] == desktop_id)
    return [window for window in desktop["windows"] if window["app"] == CHAT_APP_NAME]


def _the_chat_window(server: RunningWorkspace) -> dict[str, Any]:
    (window,) = _chat_windows(server)
    return window


def _wait_for_chat_window_path(
    server: RunningWorkspace, is_reported: Callable[[str], bool], described: str
) -> dict[str, Any]:
    """Wait until the one chat window's stored path satisfies ``is_reported``.

    A launch points the window at the path the intake answered (a selection, with a pending intake's token
    when the root has to finish it), and the root reports the selection alone once it has.
    """

    def _has_reported() -> bool:
        windows = _chat_windows(server)
        return len(windows) == 1 and is_reported(windows[0]["path"])

    wait_for(
        _has_reported,
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"the chat window never reported {described}",
    )
    return _the_chat_window(server)


def _client_id(page: Page) -> str:
    client_id = page.evaluate("() => localStorage.getItem('si-client-id')")
    assert isinstance(client_id, str) and client_id
    return client_id


def _wait_for_client_on_desktop(server: RunningWorkspace, client_id: str, desktop_id: str) -> None:
    """Wait until the shell records the client on ``desktop_id``: an op without a desktop of its own lands on
    the client's active desktop as the shell knows it, which the client reports over its socket."""
    wait_for(
        lambda: any(
            client["id"] == client_id and client["active_desktop"] == desktop_id
            for client in get_json(f"{server.shell_url}/api/clients")["clients"]
        ),
        timeout=15.0,
        poll_interval=0.1,
        error_message=f"the shell never recorded the client on desktop {desktop_id}",
    )


def _land(page: Page, server: RunningWorkspace, query: str = "") -> None:
    """Open the shell and wait for the home desktop's backdrop and the chat's seeded shortcut."""
    page.goto(f"{server.shell_url}/{query}")
    expect(page.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]')).to_be_visible(timeout=15000)
    expect(page.locator(f'[data-shortcut="{CHAT_APP_NAME}:root"]')).to_be_visible(timeout=15000)


def _open_fixture_chat_root(page: Page, server: RunningWorkspace) -> None:
    """Land on the shell through a link that opens the chat root with the fixture chat selected (desktop-interface
    plan section 9.1: the root at ``/?chat=<id>``), and wait for the window's page."""
    _land(page, server, "?" + urllib.parse.urlencode({"open": f"{CHAT_APP_NAME}:{_FIXTURE_ROOT_PATH}"}))
    expect(page.locator("iframe[data-live-page]")).to_have_count(1, timeout=15000)


def _open_fixture_chat(page: Page, server: RunningWorkspace) -> None:
    """Open the fixture chat through its link and wait for its transcript."""
    _open_fixture_chat_root(page, server)
    expect(_chat(page).locator(".message-list").first).to_be_visible(timeout=15000)


def _start_new_chat(page: Page, server: RunningWorkspace) -> FrameLocator:
    """Start a chat from the chat list's New chat button, in the chat window a link opens; return that chat's frame."""
    _open_fixture_chat_root(page, server)
    _chat_root(page).locator(".chat-rail-new").first.click()
    return _shown_chat(page)


def _shown_chat(page: Page) -> FrameLocator:
    """The chat the root shows now (after a reload, the one the window's path selects)."""
    return _chat(page, None)


def _post_op(server: RunningWorkspace, body: dict[str, Any]) -> int:
    """Post one op to the shell's op route, as an agent does. The route's status: 200 for an applied op, the
    refusal's code for a 404 or 412 (a window or client the shell does not know yet), 0 when unreachable."""
    request = urllib.request.Request(
        f"{server.shell_url}/api/layout/broadcast",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status)
    except urllib.error.HTTPError as e:
        if e.code in (404, 412):
            return int(e.code)
        raise AssertionError(f"op refused with HTTP {e.code}: {e.read().decode(errors='replace')}") from e
    except (TimeoutError, urllib.error.URLError):
        return 0


def _post_chat_json(
    server: RunningWorkspace, path: str, body: dict[str, Any], expected_status: int = 200
) -> dict[str, Any]:
    """POST ``body`` as JSON to the chat app's ``path``; the parsed answer, which must come under ``expected_status``."""
    request = urllib.request.Request(
        f"{server.chat_url}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == expected_status, f"{path} answered {response.status}"
        answer = json.loads(response.read())
    assert isinstance(answer, dict)
    return answer


def _post_intake(server: RunningWorkspace, body: dict[str, Any]) -> str:
    """Post one intake to the chat app, as the shell's launch does for a POST launch path; the path it answers."""
    return str(_post_chat_json(server, "/api/chats/intake", body)["path"])


def _navigate_chat_window(server: RunningWorkspace, client_id: str, path: str) -> None:
    """Point the client's view of the one chat window at ``path``, as the shell's launch does after an intake."""
    navigated = _post_op(
        server,
        {
            "op": "navigate",
            "args": {"window": _the_chat_window(server)["id"], "path": path, "client": client_id},
            "requester": None,
        },
    )
    assert navigated == 200


def _open_fixture_chat_by_op(server: RunningWorkspace, client_id: str) -> None:
    """Open the chat root on the fixture chat on the client's active desktop with the desktop ``open`` op, as an
    agent does, whatever other desktops show. Retried until the shell has registered the client."""
    body = {
        "op": "open",
        "args": {"app": CHAT_APP_NAME, "path": _FIXTURE_ROOT_PATH, "client": client_id},
        "requester": None,
    }
    wait_for(
        lambda: _post_op(server, body) == 200,
        timeout=15.0,
        poll_interval=0.2,
        error_message="the open op never succeeded",
    )


def _taskbar_entry(page: Page, window_id: str) -> Locator:
    return page.locator(f'[data-taskbar-entry="{window_id}"]')


# the chat page


@pytest.mark.timeout(60, func_only=False)
def test_chat_transcript_area_is_on_the_page_surface(e2e_server: RunningWorkspace, page: Page) -> None:
    """The chat conversation panel and its composer footer render on the design system's page surface."""
    _open_fixture_chat(page, e2e_server)

    content = _chat(page).locator(".app-content")
    expect(content).to_be_visible(timeout=15000)
    expect(content.locator(".message-list")).to_have_count(1)

    surface = _chat_frame(page).evaluate(
        """() => {
            const probe = document.createElement("div");
            probe.style.backgroundColor = "var(--color-surface)";
            document.body.appendChild(probe);
            const color = getComputedStyle(probe).backgroundColor;
            probe.remove();
            return color;
        }"""
    )
    assert surface not in ("", "rgba(0, 0, 0, 0)"), "the page surface token resolves to no colour"
    content_bg = _chat_frame(page).eval_on_selector(".app-content", "e => getComputedStyle(e).backgroundColor")
    assert content_bg == surface, f"chat transcript area should be on the page surface {surface}, got {content_bg}"
    footer_bg = _chat_frame(page).eval_on_selector(".app-footer", "e => getComputedStyle(e).backgroundColor")
    assert footer_bg == surface, f"composer footer should be on the page surface {surface}, got {footer_bg}"


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_waiting_on_background_tasks_shows_the_wait_in_the_list_and_the_strip(
    tmp_path: Path, page: Page
) -> None:
    """Between turns with tasks pending, the list draws the dashed ring and the strip the wait line, which opens
    into one row per task; reduced motion holds the ring still, and the wait goes when the tasks do."""
    with _running_e2e_server(tmp_path, background_tasks_root=tmp_path / "background_tasks") as server:
        manager = server.chat_state.agent_manager
        agent = manager.get_agent_by_id(FIXTURE_AGENT_ID)
        assert agent is not None
        seed_agent_state(
            manager,
            FIXTURE_AGENT_ID,
            name=agent.name,
            state="WAITING",
            labels=agent.labels,
            activity_state=ActivityState.IDLE,
        )
        reader = manager._background_tasks
        assert reader is not None
        write_background_task_marker(reader, FIXTURE_AGENT_ID, "build", os.getpid(), "Rebuild the worker image")
        write_background_task_marker(reader, FIXTURE_AGENT_ID, "migrate", os.getpid(), "Migrate the schema")
        manager._background_tasks_poller.start()
        _open_fixture_chat(page, server)

        row = _chat_root(page).locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]')
        expect(row).to_have_attribute("data-status", "background", timeout=15000)
        ring = row.locator(".chat-rail-dot")
        expect(ring).to_have_class(re.compile(r"chat-rail-dot--dashed"))
        assert ring.evaluate("e => getComputedStyle(e).animationName") == "chat-rail-spin"
        assert ring.evaluate("e => getComputedStyle(e).borderTopStyle") == "dashed"

        wait_line = _chat(page).locator(".background-tasks-line__summary")
        expect(wait_line).to_contain_text("Waiting on 2 background tasks", timeout=15000)
        expect(_chat(page).locator(".background-tasks-line__task")).to_have_count(0)
        wait_line.click()
        expect(_chat(page).locator(".background-tasks-line__description")).to_have_text(
            ["Rebuild the worker image", "Migrate the schema"]
        )
        page.screenshot(path=str(tmp_path / "background-wait.png"))

        page.emulate_media(reduced_motion="reduce")
        assert ring.evaluate("e => getComputedStyle(e).animationName") == "none"

        remove_background_task_marker(reader, FIXTURE_AGENT_ID, "build")
        remove_background_task_marker(reader, FIXTURE_AGENT_ID, "migrate")
        expect(row).to_have_attribute("data-status", "idle", timeout=15000)
        expect(_chat(page).locator(".background-tasks-line")).to_have_count(0)


@pytest.mark.timeout(60, func_only=False)
def test_conversation_and_composer_render(e2e_server: RunningWorkspace, page: Page) -> None:
    """The opened chat shows both sides of its conversation and a composer whose send button lights up with the text."""
    _open_fixture_chat(page, e2e_server)

    expect(_chat(page).locator(".message-user").first).to_contain_text("Hello agent!")
    expect(_chat(page).locator(".message-assistant").first).to_contain_text("Hello! How can I help you?")

    textarea = _chat(page).locator(".message-input-textbox")
    expect(textarea).to_be_visible(timeout=15000)
    send_button = _chat(page).locator(".message-input-send-button")
    expect(send_button).to_be_disabled()
    textarea.fill("test message")
    expect(send_button).to_be_enabled()


# A quote's design tokens as the chat page resolves them.
_QUOTE_TOKENS_JS = """
() => {
  const probe = document.createElement("div");
  probe.style.color = "var(--color-content-subtle)";
  probe.style.borderLeftColor = "var(--color-border-strong)";
  document.body.appendChild(probe);
  const style = getComputedStyle(probe);
  const tokens = { text: style.color, rule: style.borderLeftColor };
  probe.remove();
  return tokens;
}
"""


@pytest.mark.timeout(60, func_only=False)
def test_a_heading_that_opens_a_reply_sits_close_to_the_top_of_its_bubble_and_a_quote_is_ruled_at_its_left(
    e2e_server: RunningWorkspace, page: Page, tmp_path: Path
) -> None:
    """A heading is set off from the text above it by 20px; one that opens a reply has none above it, and keeps 4px.
    A quote is subtle text behind a 2px rule at its left, 8px from it."""
    text = "## Describe the problem\n\nGo ahead.\n\n> Example: I feel scattered.\n\n## Then what\n\nWe build it."
    reply = [{"type": "text", "text": text}]
    with open(e2e_server.session_file, "a") as handle:
        handle.write(json.dumps(assistant_record("heading-a-1", "2026-01-01T00:02:00Z", reply, "end_turn")) + "\n")
    _open_fixture_chat(page, e2e_server)

    headings = _chat(page).locator(".message-assistant").last.locator(".markdown-content h2")
    expect(headings).to_have_text(["Describe the problem", "Then what"], timeout=15000)
    expect(headings.first).to_have_css("margin-top", "4px")
    expect(headings.last).to_have_css("margin-top", "20px")

    quote = _chat(page).locator(".message-assistant").last.locator(".markdown-content blockquote")
    expect(quote).to_have_text("Example: I feel scattered.")
    expect(quote).to_have_css("border-left-width", "2px")
    expect(quote).to_have_css("border-left-style", "solid")
    expect(quote).to_have_css("padding-left", "8px")
    tokens = _chat_frame(page).evaluate(_QUOTE_TOKENS_JS)
    expect(quote).to_have_css("color", tokens["text"])
    expect(quote).to_have_css("border-left-color", tokens["rule"])
    page.screenshot(path=str(tmp_path / "heading-and-quote.png"))


def _set_fixture_agent(server: RunningWorkspace, agent_state: str, activity_state: ActivityState) -> None:
    """Put the fixture chat's agent in a state, and tell the pages."""
    manager = server.chat_state.agent_manager
    agent = manager.get_agent_by_id(FIXTURE_AGENT_ID)
    assert agent is not None
    seed_agent_state(
        manager,
        FIXTURE_AGENT_ID,
        name=agent.name,
        state=agent_state,
        labels=agent.labels,
        activity_state=activity_state,
    )
    manager._broadcast_chats_updated()


def _offer_fixed_suggestions(server: RunningWorkspace, labels: Sequence[str]) -> str:
    """Store a set of the chat app's own under the fixture chat's last reply, and tell the pages: its pills show at
    once. Return that reply's event id."""
    state = server.chat_state
    chat_id = ChatId(FIXTURE_AGENT_ID)
    events = get_json(f"{server.chat_url}/api/chats/{FIXTURE_AGENT_ID}/events")["events"]
    reply_event_id = [event["event_id"] for event in events if event["type"] == "assistant_message"][-1]
    state.agent_manager.suggestion_store.write(
        chat_id,
        ChatSuggestions(
            after_event_id=reply_event_id,
            source=SuggestionSource.FIXED,
            suggestions=tuple(
                Suggestion(suggestion_id=f"start-{index}", label=label) for index, label in enumerate(labels)
            ),
        ),
    )
    state.broadcaster.broadcast_suggestions_updated(chat_id)
    return reply_event_id


# What a pill's number is drawn as, and where its words start: the number is the page's style, no part of its text.
_PILL_NUMBERS_AND_LABEL_LEFTS_JS = """
(pills) => pills.map((pill) => ({
  number: getComputedStyle(pill, '::before').content,
  labelLeft: pill.querySelector('.suggestion-pill-label').getBoundingClientRect().left,
}))
"""

# The check drawn on a pill, against the pill and its label: where it is, and whether it has any size.
_PILL_CHECK_JS = """
(pill) => {
  const check = pill.querySelector('.suggestion-pill-check svg').getBoundingClientRect();
  const label = pill.querySelector('.suggestion-pill-label').getBoundingClientRect();
  const box = pill.getBoundingClientRect();
  return {
    width: check.width,
    dropBelowTheBaseline: getComputedStyle(pill.querySelector('.suggestion-pill-check')).top,
    isInsideThePill: check.left >= box.left && check.top >= box.top && check.bottom <= box.bottom,
    gapToTheLabel: label.left - check.right,
  };
}
"""

# Where what is drawn behind a piece of the strip ends: the piece's bottom edge, less the backdrop's own offset.
_BACKDROP_BOTTOM_JS = """
(piece) => piece.getBoundingClientRect().bottom - parseFloat(getComputedStyle(piece, '::before').bottom)
"""

# Where the composer's own text starts: the left edge of its text box, past that box's padding.
_COMPOSER_TEXT_LEFT_JS = """
(field) => field.getBoundingClientRect().left + parseFloat(getComputedStyle(field).paddingLeft)
"""


def _assert_pills_are_a_numbered_list_at_the_left(
    pills: Locator, column: Locator, checked_index: int | None = None
) -> None:
    """One pill to a row, all as wide as the widest, each numbered, on the left half of the column. The pill at
    ``checked_index`` is the one already picked: it carries a check where its number would be."""
    boxes = [_box(pills.nth(index)) for index in range(pills.count())]
    assert len(boxes) > 1
    column_box = _box(column)
    for upper, lower in zip(boxes, boxes[1:], strict=False):
        assert lower["top"] >= upper["bottom"], "each pill has a row of its own"
    assert max(box["right"] - box["left"] for box in boxes) - min(box["right"] - box["left"] for box in boxes) < 1
    for box in boxes:
        assert abs(box["left"] - boxes[0]["left"]) < 1, "the pills start at one edge"
        assert box["left"] < column_box["left"] + (column_box["right"] - column_box["left"]) / 3, (
            "the pills sit at the left of the column"
        )
    drawn = pills.evaluate_all(_PILL_NUMBERS_AND_LABEL_LEFTS_JS)
    for index, pill in enumerate(drawn):
        if index == checked_index:
            assert pill["number"] == "none", "a check stands in for the picked pill's number"
        else:
            assert "counter(suggestion)" in pill["number"], "each pill is numbered"
    assert max(pill["labelLeft"] for pill in drawn) - min(pill["labelLeft"] for pill in drawn) < 1


def _assert_pill_words_start_where_the_composers_text_does(pills: Locator, chat: FrameLocator) -> None:
    text_left = chat.locator(".message-input-textbox").evaluate(_COMPOSER_TEXT_LEFT_JS)
    for pill in pills.evaluate_all(_PILL_NUMBERS_AND_LABEL_LEFTS_JS):
        assert abs(pill["labelLeft"] - text_left) < 1, "a pill's words start where the composer's text does"


@pytest.mark.timeout(120, func_only=False)
def test_a_replys_suggestions_float_above_the_composer_and_stay_under_the_reply_once_answered(
    e2e_server: RunningWorkspace, page: Page, tmp_path: Path
) -> None:
    """A reply's suggestions float over the end of the transcript, so a set that arrives moves nothing in the
    footer. The chat app's own set shows at once, as a numbered list at the left under a quiet line; a model's waits
    behind "Suggestions (N)". Once the reply is answered its set is the same line in the transcript, folded, with
    the suggestion it was answered with checked off, and another pill clicked there is sent."""
    state = e2e_server.chat_state
    manager = state.agent_manager
    messenger = manager._messenger
    assert isinstance(messenger, RecordingMngrMessenger)
    chat_id = ChatId(FIXTURE_AGENT_ID)

    def set_agent(agent_state: str, activity_state: ActivityState) -> None:
        _set_fixture_agent(e2e_server, agent_state, activity_state)

    set_agent("WAITING", ActivityState.IDLE)
    generated_labels = ["Show me what you can do", "Help me plan my week", "Build me an app", "Connect my email", "No"]
    answer = "\n".join(
        f'<suggestion recommended="true">{label}</suggestion>' if index == 0 else f"<suggestion>{label}</suggestion>"
        for index, label in enumerate(generated_labels)
    )
    completion = ScriptedOneShotCompletion([answer])
    install_suggestion_generator(state, lambda _harness: completion, InlineExecutor())
    assert state.suggestion_generator is not None
    _open_fixture_chat(page, e2e_server)
    chat = _chat(page)
    expect(chat.locator(".message-assistant").first).to_contain_text("Hello! How can I help you?")
    column = chat.locator(".suggestion-layer .chat-suggestions")
    strip = column.locator(".suggestion-strip")
    line = column.locator(".suggestion-line")
    toggle = column.locator(".suggestion-line-toggle")
    pills = chat.locator(".suggestion-layer .suggestion-pill")
    composer = chat.locator(".message-input-box")
    footer = chat.locator(".app-footer")
    answered_lines = chat.locator(".answered-reply-suggestions")

    # With no set, nothing of the suggestions is drawn, in the footer or over the transcript.
    expect(column).to_have_count(0)
    expect(chat.locator(".suggestion-line")).to_have_count(0)
    expect(pills).to_have_count(0)
    footer_box, composer_box = _box(footer), _box(composer)

    # The chat app's own set, under the fixture's reply, shows at once.
    fixed_labels = ["Describe what you want to make", "Get ideas for what to make", "See what Studio can do"]
    first_reply_event_id = _offer_fixed_suggestions(e2e_server, fixed_labels)

    expect(pills).to_have_text(fixed_labels, timeout=15000)
    expect(toggle).to_have_text("Hide")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(toggle).to_have_accessible_name("Hide suggestions")
    disable = column.locator(".suggestion-strip-disable")
    expect(disable).to_have_text("Disable")
    expect(disable).to_have_accessible_name("Disable suggestions")
    _chat_frame(page).wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
    _assert_pills_are_a_numbered_list_at_the_left(pills, column)
    _assert_pill_words_start_where_the_composers_text_does(pills, chat)
    # The line is over the pills, the whole strip over the transcript and clear of the footer.
    assert _box(line)["bottom"] <= _box(pills.first)["top"]
    assert _box(pills.last)["bottom"] <= _box(footer)["top"]
    assert _box(footer) == footer_box, "the footer keeps its box"
    # What is drawn behind the pills stops short of the composer, whose focus ring stands 1px proud of its box.
    assert _box(composer)["top"] - column.locator(".suggestion-strip-body").evaluate(_BACKDROP_BOTTOM_JS) >= 2
    assert _box(composer) == composer_box, "the composer does not move"
    # The button that hides the suggestions starts the line, and the word that switches them off ends it, where
    # the pills end, 2px short of their edge. That word waits until the pointer is on the strip.
    assert _box(toggle)["left"] < _box(disable)["left"]
    assert abs(_box(pills.first)["right"] - 2 - _box(disable)["right"]) < 1
    expect(disable).to_have_css("opacity", "0")
    strip.hover()
    expect(disable).to_have_css("opacity", "1")
    page.screenshot(path=str(tmp_path / "1-fixed-set-shown.png"))

    # A turn starts, opened by the set's last suggestion: the set leaves the composer for the transcript, under
    # its reply and hidden.
    _append_user_turn(e2e_server.session_file, "sugg-u-1", fixed_labels[2])
    set_agent("RUNNING", ActivityState.THINKING)

    expect(answered_lines).to_have_count(1, timeout=15000)
    first_answered = chat.locator(f'.answered-reply-suggestions[data-after-event-id="{first_reply_event_id}"]')
    answered_toggle = first_answered.locator(".suggestion-line-toggle")
    expect(answered_toggle).to_have_text("Suggestions (3)")
    expect(answered_toggle).to_have_attribute("aria-expanded", "false")
    expect(pills).to_have_count(0)
    expect(column).to_have_count(0)
    assert _box(footer) == footer_box

    # The reply lands, and a model's set for it waits behind the line.
    reply = [{"type": "text", "text": "Here is a plan for your week."}]
    with open(e2e_server.session_file, "a") as handle:
        handle.write(json.dumps(assistant_record("sugg-a-1", "2026-01-01T00:02:00Z", reply, "end_turn")) + "\n")
    set_agent("WAITING", ActivityState.IDLE)
    expect(chat.locator(".message-assistant").last).to_contain_text("Here is a plan for your week.", timeout=15000)
    composer_box_before_the_set = _box(composer)
    state.suggestion_generator.consider_turn_end(chat_id)

    expect(toggle).to_have_text("Suggestions (5)", timeout=15000)
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(pills).to_have_count(0)
    expect(column.locator(".suggestion-strip-disable")).to_have_count(0)
    assert _box(composer) == composer_box_before_the_set, "the set's arrival moves nothing"
    assert _box(toggle)["bottom"] <= _box(footer)["top"]
    assert _box(composer)["top"] - toggle.evaluate(_BACKDROP_BOTTOM_JS) >= 2
    page.screenshot(path=str(tmp_path / "2-generated-set-line.png"))

    toggle.click()

    expect(pills).to_have_text(generated_labels)
    expect(pills.first).to_have_class(re.compile(r"suggestion-pill--recommended"))
    expect(pills.nth(1)).not_to_have_class(re.compile(r"suggestion-pill--recommended"))
    expect(toggle).to_have_text("Hide")
    _chat_frame(page).wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
    _assert_pills_are_a_numbered_list_at_the_left(pills, column)
    _assert_pill_words_start_where_the_composers_text_does(pills, chat)
    assert _box(composer) == composer_box_before_the_set
    page.screenshot(path=str(tmp_path / "3-generated-set-shown.png"))

    # The answered reply kept its line: its pills open under it, and one clicked there is sent.
    toggle.click()
    expect(pills).to_have_count(0)
    expect(answered_lines).to_have_count(1)
    answered_toggle.click()

    answered_pills = first_answered.locator(".suggestion-pill")
    expect(answered_pills).to_have_text(fixed_labels)
    expect(answered_toggle).to_have_text("Hide")
    expect(first_answered.locator(".suggestion-strip-disable")).to_have_count(0)
    assert _box(answered_toggle)["bottom"] <= _box(answered_pills.first)["top"]
    _assert_pills_are_a_numbered_list_at_the_left(answered_pills, chat.locator(".message-list"), checked_index=2)
    # The suggestion the reply was answered with is checked off: a check before its words, which start where the
    # others' do, and the pill dimmed and no longer to be clicked. The others are as they were.
    picked = answered_pills.nth(2)
    expect(first_answered.locator(".suggestion-pill--picked")).to_have_text([fixed_labels[2]])
    expect(picked).to_be_disabled()
    expect(picked).to_have_attribute("aria-pressed", "true")
    expect(picked).to_have_css("opacity", "0.4")
    expect(picked).to_have_css("pointer-events", "none")
    check = picked.evaluate(_PILL_CHECK_JS)
    assert check["width"] == 12
    assert check["dropBelowTheBaseline"] == "1px"
    assert check["isInsideThePill"]
    assert 2 <= check["gapToTheLabel"] <= 6
    expect(answered_pills.nth(1)).to_be_enabled()
    expect(answered_pills.nth(1)).to_have_css("opacity", "1")
    page.screenshot(path=str(tmp_path / "4-answered-reply-line-shown.png"))

    answered_pills.nth(1).click()

    wait_for(lambda: (FIXTURE_AGENT_ID, fixed_labels[1]) in messenger.sent, timeout=10.0)
    expect(answered_toggle).to_have_text("Hide")
    # That send answered the second reply, whose set joins the first's in the transcript.
    expect(answered_lines).to_have_count(2)
    expect(toggle).to_have_count(0)


@pytest.mark.timeout(90, func_only=False)
def test_things_to_try_are_offered_on_a_chat_nobody_has_spoken_in_and_go_for_good_on_its_first_message(
    tmp_path: Path, page: Page
) -> None:
    """With no first conversation under way, a chat nobody has spoken in shows the Things to try strip above the
    composer: a quiet line naming it, with the word that switches it off, over the things this page can point at.
    The chat's first message takes the strip away, and nothing is left to open it by."""
    with _running_e2e_server(tmp_path, session_events=_WELCOME_ONLY_SESSION_EVENTS) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-list")).to_contain_text("Welcome! What shall we build?")
        column = chat.locator(".suggestion-layer .chat-suggestions")
        strip = column.locator('.suggestion-strip[data-placement="new_chat"]')
        pills = strip.locator(".suggestion-strip-pills .suggestion-pill")
        line = column.locator(".suggestion-line")
        disable = strip.locator(".suggestion-line .suggestion-strip-disable")
        footer = chat.locator(".app-footer")

        # No Imbue Studio app frames this workspace, so the one suggestion that needs one is not offered.
        expect(pills).to_have_text(["Build an app", "Connect your data", "Work in parallel"], timeout=15000)
        expect(strip).to_have_attribute("aria-label", "Things to try")
        expect(disable).to_have_text("Disable")
        expect(disable).to_have_accessible_name("Disable new chat suggestions")
        # The strip's line is the column's one quiet line: the strip's name as words, with nothing to fold the
        # pills away by, and the word that switches the strip off.
        expect(line).to_have_count(1)
        expect(line.locator(".suggestion-line-label")).to_have_text("Things to try")
        expect(line.locator(".suggestion-line-toggle")).to_have_count(0)
        expect(line.get_by_role("button")).to_have_count(1)
        _chat_frame(page).wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
        _assert_pills_are_a_numbered_list_at_the_left(pills, column)
        _assert_pill_words_start_where_the_composers_text_does(pills, chat)
        assert _box(line)["bottom"] <= _box(pills.first)["top"]
        assert abs(_box(pills.first)["right"] - 2 - _box(disable)["right"]) < 1
        assert _box(pills.last)["bottom"] <= _box(footer)["top"]
        strip.hover()
        expect(disable).to_have_css("opacity", "1")
        page.screenshot(path=str(tmp_path / "new-chat-strip.png"))

        textbox = chat.locator(".message-input-textbox")
        textbox.fill("Plan my week")
        textbox.press("Enter")

        expect(strip).to_have_count(0)
        expect(chat.locator(".suggestion-pill")).to_have_count(0)
        # Nothing is left to bring the strip back: its line went with it.
        expect(column).to_have_count(0)
        expect(chat.locator(".suggestion-line")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "new-chat-strip-gone.png"))


@pytest.mark.timeout(90, func_only=False)
def test_the_connect_your_data_suggestion_asks_the_chats_agent_for_help_connecting_data(
    tmp_path: Path, page: Page
) -> None:
    """ "Connect your data" among the Things to try sends the chat's agent "Can you help me connect my data?" as the
    chat's first message, which takes the strip away."""
    with _running_e2e_server(tmp_path, session_events=_WELCOME_ONLY_SESSION_EVENTS) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        pills = chat.locator('.suggestion-layer [data-placement="new_chat"] .suggestion-strip-pills .suggestion-pill')
        connect_data = pills.filter(has_text="Connect your data")
        expect(connect_data).to_have_count(1, timeout=15000)

        connect_data.click()

        wait_for(lambda: (FIXTURE_AGENT_ID, _CONNECT_DATA_REQUEST_TEXT) in messenger.sent, timeout=10.0)
        assert len(messenger.sent) == 1
        expect(chat.locator('.suggestion-strip[data-placement="new_chat"]')).to_have_count(0)
        expect(chat.locator(".message-input-textbox")).to_have_value("")


@pytest.mark.timeout(90, func_only=False)
def test_the_build_an_app_suggestion_asks_the_chats_agent_for_help_building_one(tmp_path: Path, page: Page) -> None:
    """ "Build an app" among the Things to try sends the chat's agent "Can you help me build an app?" as the chat's
    first message, behind the block that asks for its scripted reply, which takes the strip away and draws no coach
    mark."""
    with _running_e2e_server(tmp_path, session_events=_WELCOME_ONLY_SESSION_EVENTS) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        pills = chat.locator('.suggestion-layer [data-placement="new_chat"] .suggestion-strip-pills .suggestion-pill')
        build_app = pills.filter(has_text="Build an app")
        expect(build_app).to_have_count(1, timeout=15000)

        build_app.click()

        wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)], timeout=10.0)
        expect(chat.locator('.suggestion-strip[data-placement="new_chat"]')).to_have_count(0)
        expect(chat.locator(".message-input-textbox")).to_have_value("")
        expect(chat.locator(".coach-mark")).to_have_count(0)


# Whether the pills in the layer over the transcript have finished rising in, so their boxes are where they stay.
_PILLS_HAVE_RISEN_JS = "() => document.querySelector('.suggestion-layer-scroll')?.getAnimations().length === 0"

# Whether the transcript is taller than its viewport and scrolled all the way down.
_TRANSCRIPT_SCROLLS_AND_IS_AT_BOTTOM_JS = (
    "() => { const el = document.querySelector('.transcript-scroll'); "
    "return el.scrollHeight > el.clientHeight * 2 && el.scrollHeight - el.scrollTop - el.clientHeight <= 1; }"
)

# Whether the transcript has moved up from ``before`` by more than 100px.
_TRANSCRIPT_SCROLLED_UP_FROM_JS = "(before) => document.querySelector('.transcript-scroll').scrollTop < before - 100"

# The transcript's scrollTop once it has stopped moving: unchanged over ten animation frames.
_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS = """
async () => {
  const el = document.querySelector('.transcript-scroll');
  let last = el.scrollTop;
  let stillFrames = 0;
  while (stillFrames < 10) {
    await new Promise((resolve) => requestAnimationFrame(resolve));
    stillFrames = el.scrollTop === last ? stillFrames + 1 : 0;
    last = el.scrollTop;
  }
  return last;
}
"""

# What lies under a point beside the pills and under the middle of the first pill: the point is inside the layer's
# box, level with the first pill and 40px in from the layer's right edge.
_HITS_BESIDE_AND_ON_THE_FIRST_PILL_JS = """
() => {
  const layer = document.querySelector('.suggestion-layer').getBoundingClientRect();
  const pill = document.querySelector('.suggestion-layer .suggestion-pill').getBoundingClientRect();
  const y = (pill.top + pill.bottom) / 2;
  const beside = document.elementFromPoint(layer.right - 40, y);
  const onPill = document.elementFromPoint((pill.left + pill.right) / 2, y);
  return {
    isPointRightOfThePill: layer.right - 40 > pill.right,
    isPointInTheLayerBox: layer.top <= y && y <= layer.bottom,
    isBesideInTheLayer: beside.closest('.suggestion-layer') !== null,
    isBesideInTheMessageList: beside.closest('.message-list') !== null,
    isOnPillAPill: onPill.closest('.suggestion-pill') !== null,
  };
}
"""

_START_LABELS = [START_DESCRIBE_LABEL, START_SHOWCASE_LABEL, START_LEARN_LABEL]


def _open_long_idle_chat(page: Page, server: RunningWorkspace) -> None:
    """Open the fixture chat, whose turn is over and whose transcript is taller than its window, at its end."""
    _set_fixture_agent(server, "WAITING", ActivityState.IDLE)
    _open_fixture_chat(page, server)
    expect(_chat(page).locator(".turn-done-mark")).to_have_count(1, timeout=15000)
    _chat_frame(page).wait_for_function(_TRANSCRIPT_SCROLLS_AND_IS_AT_BOTTOM_JS, timeout=15000)


def _show_start_pills(page: Page, server: RunningWorkspace, labels: Sequence[str] = _START_LABELS) -> Locator:
    """Offer the fixture chat's last reply a set whose pills show at once, and return the pills once in place."""
    _offer_fixed_suggestions(server, labels)
    pills = _chat(page).locator(".suggestion-layer .suggestion-pill")
    expect(pills).to_have_text(list(labels), timeout=15000)
    _chat_frame(page).wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
    return pills


@pytest.mark.timeout(90, func_only=False)
def test_open_suggestion_pills_float_over_the_end_of_the_transcript_and_leave_the_footer_as_it_is(
    tmp_path: Path, page: Page
) -> None:
    """At the end of a chat, the line under the last reply saying when it was ends some 36px above the strip of
    suggestions (room for what is drawn behind the strip to fade out): its quiet line, with the pills under it once
    they are shown. The strip is drawn over the
    transcript's area, above the footer, whose box and composer stay where they are as the strip comes and its
    pills are folded away."""
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(12)) as server:
        _open_long_idle_chat(page, server)
        chat = _chat(page)
        frame = _chat_frame(page)
        area = chat.locator(".chat-transcript-area")
        footer = chat.locator(".app-footer")
        line = chat.locator(".suggestion-layer .suggestion-line")
        toggle = chat.locator(".suggestion-layer .suggestion-line-toggle")
        composer = chat.locator(".message-input-box")
        end_mark = chat.locator(".last-message-mark")

        expect(line).to_have_count(0)
        footer_box, composer_box = _box(footer), _box(composer)

        pills = _show_start_pills(page, server)

        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        assert 24 <= _box(line)["top"] - _box(end_mark)["bottom"] <= 44
        assert _box(line)["bottom"] <= _box(pills.first)["top"]
        area_box = _box(area)
        for index in range(pills.count()):
            pill_box = _box(pills.nth(index))
            assert area_box["top"] <= pill_box["top"] and pill_box["bottom"] <= area_box["bottom"]
            assert pill_box["bottom"] <= footer_box["top"]
        assert _box(footer) == footer_box, "the footer keeps its box with the pills shown"
        assert _box(composer) == composer_box
        page.screenshot(path=str(tmp_path / "1-pills-shown-at-the-end.png"))

        toggle.click()

        expect(pills).to_have_count(0)
        expect(toggle).to_have_text("Suggestions (3)")
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        assert _box(footer) == footer_box, "the footer keeps its box with the pills hidden"
        assert _box(composer) == composer_box
        assert _box(line)["bottom"] <= footer_box["top"]
        assert 24 <= _box(line)["top"] - _box(end_mark)["bottom"] <= 44
        page.screenshot(path=str(tmp_path / "2-pills-hidden-at-the-end.png"))


# The pill's design tokens as the chat page resolves them, so the test pins the pill to the tokens rather than to
# values copied out of tokens.css.
_SUGGESTION_PILL_TOKENS_JS = """
() => {
  const probe = document.createElement("div");
  probe.style.backgroundColor = "var(--color-surface-raised)";
  probe.style.borderTopColor = "var(--color-neutral-8)";
  probe.style.fontSize = "var(--text-caption-tight)";
  probe.style.lineHeight = "var(--text-caption-tight--line-height)";
  document.body.appendChild(probe);
  const resting = getComputedStyle(probe);
  const tokens = {
    fill: resting.backgroundColor,
    edge: resting.borderTopColor,
    fontSize: resting.fontSize,
    lineHeight: resting.lineHeight,
  };
  probe.style.backgroundColor = "var(--_state-pressed-neutral)";
  tokens.pressedFill = getComputedStyle(probe).backgroundColor;
  probe.remove();
  return tokens;
}
"""

_SUGGESTION_PILL_LOOKS_JS = """
(pills) => pills.map((pill) => {
  const style = getComputedStyle(pill);
  return {
    fill: style.backgroundColor,
    edge: style.borderTopColor,
    edgeStyle: style.borderTopStyle,
    shadow: style.boxShadow,
    fontSize: style.fontSize,
    lineHeight: style.lineHeight,
  };
})
"""

_PRESSED_PILL_TRANSFORM = "matrix(0.98, 0, 0, 0.98, 0, 0)"


@pytest.mark.timeout(90, func_only=False)
def test_suggestion_pills_are_raised_dashed_caption_pills_that_give_a_little_when_pressed(
    tmp_path: Path, page: Page
) -> None:
    """A suggestion pill is drawn on the raised surface, with a dashed edge in the darker neutral, no shadow and
    the tight caption's text. Pressed, it takes the neutral pressed fill and shrinks a little; under reduced motion it takes the fill and
    keeps its size."""
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(12)) as server:
        _open_long_idle_chat(page, server)
        pills = _show_start_pills(page, server)
        frame = _chat_frame(page)
        tokens = frame.evaluate(_SUGGESTION_PILL_TOKENS_JS)
        assert tokens["fill"] != tokens["pressedFill"]

        resting = {"fill": tokens["fill"], "edge": tokens["edge"], "edgeStyle": "dashed", "shadow": "none"}
        caption = {"fontSize": tokens["fontSize"], "lineHeight": tokens["lineHeight"]}
        assert pills.evaluate_all(_SUGGESTION_PILL_LOOKS_JS) == [resting | caption] * len(_START_LABELS)

        pill = pills.first
        pill_box = _box(pill)
        area_box = _box(_chat(page).locator(".chat-transcript-area"))

        def press_the_pill() -> None:
            page.mouse.move((pill_box["left"] + pill_box["right"]) / 2, (pill_box["top"] + pill_box["bottom"]) / 2)
            page.mouse.down()

        def let_go_beside_it() -> None:
            # Off the pill, so letting go clicks nothing and sends nothing.
            page.mouse.move(area_box["left"] + 20, area_box["top"] + 20)
            page.mouse.up()

        press_the_pill()
        expect(pill).to_have_css("transform", _PRESSED_PILL_TRANSFORM)
        expect(pill).to_have_css("background-color", tokens["pressedFill"])
        let_go_beside_it()
        expect(pill).to_have_css("transform", "none")

        page.emulate_media(reduced_motion="reduce")
        press_the_pill()
        expect(pill).to_have_css("background-color", tokens["pressedFill"])
        assert pill.evaluate("(pill) => getComputedStyle(pill).transform") == "none"
        let_go_beside_it()


@pytest.mark.timeout(90, func_only=False)
def test_suggestion_pills_come_and_go_without_moving_a_reader_who_scrolled_up_or_one_off_the_end(
    tmp_path: Path, page: Page
) -> None:
    """A reader who has scrolled up sees nothing move as the pills are hidden and shown: the transcript keeps its
    place under them. A reader at the end stays at the end, with the last reply clear of the pills."""
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(30)) as server:
        _open_long_idle_chat(page, server)
        chat = _chat(page)
        frame = _chat_frame(page)
        transcript = chat.locator(".transcript-scroll")
        message_list = chat.locator(".message-list")
        toggle = chat.locator(".suggestion-layer .suggestion-line-toggle")
        end_mark = chat.locator(".last-message-mark")
        pills = _show_start_pills(page, server)
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        top_at_the_end = frame.evaluate(_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS)

        transcript.hover(position={"x": 80, "y": 80})
        page.mouse.wheel(0, -700)
        frame.wait_for_function(_TRANSCRIPT_SCROLLED_UP_FROM_JS, arg=top_at_the_end, timeout=5000)
        top_scrolled_up = frame.evaluate(_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS)
        list_box = _box(message_list)
        page.screenshot(path=str(tmp_path / "1-scrolled-up-under-the-pills.png"))

        toggle.click()
        expect(pills).to_have_count(0)
        assert frame.evaluate(_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS) == top_scrolled_up
        assert _box(message_list)["top"] == list_box["top"]

        toggle.click()
        expect(pills).to_have_count(3)
        assert frame.evaluate(_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS) == top_scrolled_up
        assert _box(message_list)["top"] == list_box["top"]

        # Back at the end, the reader stays there as the pills go and come back.
        transcript.hover(position={"x": 80, "y": 80})
        page.mouse.wheel(0, 100000)
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        toggle.click()
        expect(pills).to_have_count(0)
        assert frame.evaluate(_MAX_TRANSCRIPT_BOTTOM_GAP_JS) <= 1

        toggle.click()
        expect(pills).to_have_count(3)
        frame.wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
        assert frame.evaluate(_MAX_TRANSCRIPT_BOTTOM_GAP_JS) <= 1
        assert 24 <= _box(toggle)["top"] - _box(end_mark)["bottom"] <= 44

        # A press on the transcript stops it following its end, and the reader there is still kept at the end.
        toggle.click()
        expect(pills).to_have_count(0)
        transcript.click(position={"x": 80, "y": 80})
        toggle.click()
        expect(pills).to_have_count(3)
        frame.wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
        assert frame.evaluate(_MAX_TRANSCRIPT_BOTTOM_GAP_JS) <= 1
        assert 24 <= _box(toggle)["top"] - _box(end_mark)["bottom"] <= 44


@pytest.mark.timeout(90, func_only=False)
def test_the_space_beside_floating_suggestion_pills_is_the_transcripts_and_a_pill_takes_its_own_click(
    tmp_path: Path, page: Page
) -> None:
    """The layer the pills float in takes no pointer: a wheel turned over a pill scrolls the transcript, a point
    beside the pills hits the message underneath, and a pill is still a button that sends its label."""
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(30)) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        _open_long_idle_chat(page, server)
        frame = _chat_frame(page)
        pills = _show_start_pills(page, server)
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        top_at_the_end = frame.evaluate(_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS)

        pills.first.hover()
        page.mouse.wheel(0, -700)
        frame.wait_for_function(_TRANSCRIPT_SCROLLED_UP_FROM_JS, arg=top_at_the_end, timeout=5000)
        frame.evaluate(_TRANSCRIPT_SCROLL_TOP_ONCE_STILL_JS)

        assert frame.evaluate(_HITS_BESIDE_AND_ON_THE_FIRST_PILL_JS) == {
            "isPointRightOfThePill": True,
            "isPointInTheLayerBox": True,
            "isBesideInTheLayer": False,
            "isBesideInTheMessageList": True,
            "isOnPillAPill": True,
        }
        page.screenshot(path=str(tmp_path / "beside-the-pills.png"))

        pills.nth(1).click()

        wait_for(lambda: (FIXTURE_AGENT_ID, _START_LABELS[1]) in messenger.sent, timeout=10.0)
        expect(pills).to_have_count(0)


@pytest.mark.timeout(90, func_only=False)
def test_a_tall_list_of_suggestion_pills_keeps_to_its_share_of_the_transcript_and_scrolls_inside_it(
    tmp_path: Path, page: Page
) -> None:
    """Ten pills do not cover the transcript: the layer stops at about 60% of the transcript's height, the last
    reply still ends above it, and the list scrolls inside the layer to its last pill."""
    labels = [f"Suggestion number {index + 1}" for index in range(10)]
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(12)) as server:
        _open_long_idle_chat(page, server)
        chat = _chat(page)
        frame = _chat_frame(page)
        layer = chat.locator(".suggestion-layer")
        pills = _show_start_pills(page, server, labels)

        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        area_box, layer_box = _box(chat.locator(".chat-transcript-area")), _box(layer)
        area_height = area_box["bottom"] - area_box["top"]
        assert layer_box["bottom"] - layer_box["top"] <= 0.6 * area_height + 1
        assert layer_box["bottom"] - layer_box["top"] >= 0.4 * area_height
        assert abs(layer_box["bottom"] - area_box["bottom"]) <= 1
        assert 8 <= layer_box["top"] - _box(chat.locator(".last-message-mark"))["bottom"] <= 32
        assert _box(pills.last)["top"] >= layer_box["bottom"], "the last pill waits below the layer's edge"
        page.screenshot(path=str(tmp_path / "1-ten-pills.png"))

        pills.nth(2).hover()
        page.mouse.wheel(0, 2000)

        frame.wait_for_function(
            "() => { const el = document.querySelector('.suggestion-layer-scroll'); "
            "return el.scrollTop > 0 && el.scrollHeight - el.scrollTop - el.clientHeight <= 1; }",
            timeout=5000,
        )
        expect(pills.last).to_be_in_viewport()
        assert _box(pills.last)["bottom"] <= _box(layer)["bottom"]
        page.screenshot(path=str(tmp_path / "2-ten-pills-scrolled-to-the-last.png"))


@pytest.mark.timeout(90, func_only=False)
def test_suggestion_pills_float_over_the_transcript_in_the_phone_layout_in_line_with_its_messages(
    tmp_path: Path, page: Page
) -> None:
    """At a phone's width the pills float over the transcript the same way: a numbered list at the left of the
    transcript's own column, above a footer that keeps its box, the last reply ending just above their line."""
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(12)) as server:
        _set_fixture_agent(server, "WAITING", ActivityState.IDLE)
        _open_narrow_chat_root(page, server)
        chat = _shown_chat_of_root(page)
        frame = _chat_frame(page)
        expect(chat.locator(".turn-done-mark")).to_have_count(1, timeout=15000)
        frame.wait_for_function(_TRANSCRIPT_SCROLLS_AND_IS_AT_BOTTOM_JS, timeout=15000)
        footer = chat.locator(".app-footer")
        footer_box = _box(footer)

        labels = ["Go ahead", "Change the plan", "Stop here"]
        _offer_fixed_suggestions(server, labels)
        pills = chat.locator(".suggestion-layer .suggestion-pill")
        expect(pills).to_have_text(labels, timeout=15000)
        frame.wait_for_function(_PILLS_HAVE_RISEN_JS, timeout=5000)
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)

        line = chat.locator(".suggestion-layer .suggestion-line")
        _assert_pills_are_a_numbered_list_at_the_left(pills, chat.locator(".message-list"))
        _assert_pill_words_start_where_the_composers_text_does(pills, chat)
        assert _box(pills.last)["bottom"] <= footer_box["top"]
        assert _box(line)["top"] >= _box(chat.locator(".chat-transcript-area"))["top"]
        assert _box(footer) == footer_box
        assert 24 <= _box(line)["top"] - _box(chat.locator(".last-message-mark"))["bottom"] <= 44
        page.screenshot(path=str(tmp_path / "phone-pills-shown.png"))


def _open_first_run_chat_past_the_provider_page(page: Page, server: RunningWorkspace) -> str:
    """Open a new workspace's first chat, its provider step already ended, in a window of its own. Returns the
    chat's id."""
    manager = server.chat_state.agent_manager
    main_chat_id = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id
    finish_provider_step(manager.chat_files_root)
    _land(page, server, "?" + urllib.parse.urlencode({"open": f"{CHAT_APP_NAME}:{chat_root_path(main_chat_id)}"}))
    return main_chat_id


# Run in a chat page that holds its welcome's messages: records whether the welcome is staged, now or at any later
# moment. A welcome that plays keeps its character in the document, and a message it has not reached unseen, for
# seconds, so one that started before this ran is recorded too.
_RECORD_WHETHER_THE_WELCOME_IS_STAGED_JS = """
() => {
  const isStaged = () => document.querySelector('[data-welcome-character], .message-assistant.invisible') !== null;
  window.__welcomeStaged = isStaged();
  new MutationObserver(() => {
    if (isStaged()) window.__welcomeStaged = true;
  }).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['class'] });
}
"""

_WELCOME_MESSAGE_STARTS = ("Hi, I'm your Studio agent.", "With Studio you can", "How do you want to start?")

# The welcome character's body as drawn, and the primary colour the chat page resolves, which is the workspace
# colour's.
_WELCOME_CHARACTER_AND_PRIMARY_FILLS_JS = """
() => {
  const body = document.querySelector('[data-welcome-character] [data-character-path]');
  const probe = document.createElement('div');
  probe.style.color = 'var(--color-surface-primary-bold)';
  document.body.append(probe);
  const primary = getComputedStyle(probe).color;
  probe.remove();
  return { body: getComputedStyle(body).fill, primary };
}
"""


def _wait_for_the_welcomes_messages(page: Page, chat_id: str) -> Frame:
    """Wait until the first-run chat's page holds its welcome's messages. Returns the page's frame."""
    expect(_chat(page, chat_id).locator(".message-assistant")).to_have_count(
        len(_WELCOME_MESSAGE_STARTS), timeout=45000
    )
    return _chat_frame(page, chat_id)


def _record_whether_the_welcome_is_staged(page: Page, chat_id: str) -> Frame:
    """Once the first-run chat's page holds its welcome's messages, start recording whether it ever stages them
    (``window.__welcomeStaged``). Returns the page's frame."""
    frame = _wait_for_the_welcomes_messages(page, chat_id)
    frame.evaluate(_RECORD_WHETHER_THE_WELCOME_IS_STAGED_JS)
    return frame


def _assert_the_welcome_is_drawn_whole(chat: Frame | FrameLocator) -> None:
    """The welcome as it ends: the start suggestions open over the transcript, every message, the agent's name and
    its face beside the first message shown, and no character."""
    pills = chat.locator(".suggestion-layer .suggestion-pill")
    expect(pills).to_have_text(_START_LABELS, timeout=20000)
    # The one that starts on something to make is the recommended one, and the only one.
    expect(chat.locator(".suggestion-layer .suggestion-pill--recommended")).to_have_text([START_DESCRIBE_LABEL])
    messages = chat.locator(".message-assistant")
    expect(messages).to_have_count(len(_WELCOME_MESSAGE_STARTS))
    for index, text in enumerate(_WELCOME_MESSAGE_STARTS):
        expect(messages.nth(index)).to_contain_text(text)
        expect(messages.nth(index)).to_be_visible()
        expect(messages.nth(index)).to_have_css("opacity", "1")
    expect(chat.locator("[data-machine-header]")).to_have_css("opacity", "1")
    face = chat.locator(".machine-face")
    expect(face).to_be_visible()
    expect(face).to_have_css("opacity", "1")
    # Both read in one go: the transcript scrolls as the suggestions rise in under it.
    face_offset = messages.first.evaluate(
        "(message) => document.querySelector('.machine-face').getBoundingClientRect().top"
        " - message.getBoundingClientRect().top"
    )
    assert abs(face_offset) <= 1, "the face is not beside the first message"
    expect(chat.locator("[data-welcome-character]")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcome_is_carried_in_by_the_character_ahead_of_the_suggestions(
    tmp_path: Path, page: Page
) -> None:
    """With motion allowed the first-run chat's welcome is carried in. While it plays the character, in the
    workspace's colour, stands over the transcript, a message it has not reached keeps its place unseen, and the
    start suggestions wait: neither their pills nor their line is drawn. Once it is done the
    welcome is drawn whole, the character is gone, the suggestions rise, and the welcome is marked played."""
    with running_workspace(tmp_path) as server:
        main_chat_id = _open_first_run_chat_past_the_provider_page(page, server)
        chat = _chat(page, main_chat_id)
        frame = _record_whether_the_welcome_is_staged(page, main_chat_id)

        expect(chat.locator("[data-welcome-character]")).to_have_count(1, timeout=15000)
        fills = frame.evaluate(_WELCOME_CHARACTER_AND_PRIMARY_FILLS_JS)
        assert fills["body"] == fills["primary"], "the character is not drawn in the workspace's colour"
        expect(chat.locator(".message-assistant").nth(2)).to_have_css("visibility", "hidden")
        expect(chat.locator(".suggestion-pill")).to_have_count(0)
        expect(chat.locator(".suggestion-line")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "1-welcome-playing.png"))

        _assert_the_welcome_is_drawn_whole(chat)
        assert frame.evaluate("() => window.__welcomeStaged") is True, "the recorder never saw the welcome play"
        assert frame.evaluate(f"() => localStorage.getItem('first-run-welcome-played:{main_chat_id}')") is not None
        page.screenshot(path=str(tmp_path / "2-welcome-played.png"))


# Run in a chat page whose welcome is to play: from the frame its last message shows to 600ms after its character
# has gone, records on every frame the top of the first message and of the character's box, against the page, and
# the height of the layer the suggestions float in, into ``window.__welcomeEnd``.
_RECORD_THE_WELCOMES_END_JS = """
() => {
  window.__welcomeEnd = null;
  const frames = [];
  let characterGoneAt = null;
  const step = (now) => {
    const messages = document.querySelectorAll('.message-assistant');
    const last = messages[messages.length - 1];
    if (frames.length > 0 || (last !== undefined && last.classList.contains('welcome-message--arriving'))) {
      const character = document.querySelector('[data-welcome-character]');
      frames.push({
        first: messages[0].getBoundingClientRect().top,
        character: character === null ? null : character.getBoundingClientRect().top,
        layer: document.querySelector('.suggestion-layer').getBoundingClientRect().height,
      });
      if (character === null && characterGoneAt === null) characterGoneAt = now;
      if (characterGoneAt !== null && now - characterGoneAt > 600) {
        window.__welcomeEnd = frames;
        return;
      }
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
"""


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcomes_character_goes_straight_back_and_is_gone_before_the_suggestions_come_in(
    tmp_path: Path, page: Page
) -> None:
    """With no avatar floating over the desktop to fly into, after the welcome's last message the character goes back
    to the face beside the first message without rising past it, and the transcript holds still under it. The start
    suggestions come in only once it has gone; the transcript, kept at its end, then makes room for them in one move
    up, never coming back down."""
    with running_workspace(tmp_path) as server:
        main_chat_id = _open_first_run_chat_past_the_provider_page(page, server)
        frame = _wait_for_the_welcomes_messages(page, main_chat_id)
        frame.evaluate(_RECORD_THE_WELCOMES_END_JS)

        frame.wait_for_function("() => window.__welcomeEnd !== null", timeout=30000)
        frames = frame.evaluate("() => window.__welcomeEnd")
        with_character = [recorded for recorded in frames if recorded["character"] is not None]
        firsts = [recorded["first"] for recorded in with_character]
        assert max(firsts) - min(firsts) <= 0.5, (
            f"the transcript moved under the character: {min(firsts)}..{max(firsts)}"
        )
        assert all(recorded["layer"] == 0 for recorded in with_character), (
            "the suggestions came in under the character"
        )
        assert any(recorded["layer"] > 0 for recorded in frames), (
            "the suggestions never came in after the character had gone"
        )
        assert all(later["first"] <= earlier["first"] + 0.5 for earlier, later in itertools.pairwise(frames)), (
            "the transcript came back down after making room for the suggestions"
        )
        # Against the first message, so that the character's own path is measured whatever the transcript does.
        heights = [recorded["character"] - recorded["first"] for recorded in with_character]
        assert heights[0] - heights[-1] > 100, "the recording did not start with the character beside the last message"
        assert min(heights) >= heights[-1] - 0.5, "the character rose past the face it went back to"
        _assert_the_welcome_is_drawn_whole(_chat(page, main_chat_id))


# Run in the shell's document while a first-run chat's welcome plays: records on every frame, in epoch milliseconds,
# the box of the character flying into the floating avatar (null while none is), whether the floating avatar is out
# of sight, and the avatar's box, into ``window.__avatarFlight``: until 600ms after a flight has landed, or for 15
# seconds, well past the welcome's end, when no flight has set off by then.
_RECORD_THE_AVATARS_FLIGHT_JS = """
() => {
  window.__avatarFlight = null;
  const frames = [];
  const startedAt = performance.now();
  let hasFlown = false;
  let landedAt = null;
  const boxOf = (element) => {
    if (element === null) return null;
    const box = element.getBoundingClientRect();
    return { x: box.x, y: box.y, width: box.width, height: box.height };
  };
  const step = (now) => {
    const flier = document.querySelector('[data-avatar-flight]');
    const entry = document.querySelector('[data-floating-entries] [data-pinned-entry][data-entry-style="avatar"]');
    frames.push({
      at: Date.now(),
      flier: boxOf(flier),
      isAvatarHidden: entry !== null && getComputedStyle(entry).visibility === 'hidden',
      avatar: boxOf(entry === null ? null : entry.querySelector('[data-avatar-kind="character"]')),
    });
    if (flier !== null) hasFlown = true;
    else if (hasFlown && landedAt === null) landedAt = now;
    const isLandingSeen = landedAt !== null && now - landedAt > 600;
    const isNoFlightComing = !hasFlown && now - startedAt > 15000;
    if (isLandingSeen || isNoFlightComing) {
      window.__avatarFlight = frames;
      return;
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
"""

# Run in a chat page whose welcome's character is on screen: records, on every frame it is still seen, when that was
# (epoch milliseconds) and its box in the page, into ``window.__welcomeCharacterLastSeen``.
_RECORD_WHERE_THE_WELCOMES_CHARACTER_WAS_LAST_SEEN_JS = """
() => {
  window.__welcomeCharacterLastSeen = null;
  const step = () => {
    const character = document.querySelector('[data-welcome-character]');
    if (character === null) return;
    if (getComputedStyle(character).visibility !== 'hidden') {
      const box = character.getBoundingClientRect();
      window.__welcomeCharacterLastSeen = {
        at: Date.now(),
        box: { x: box.x, y: box.y, width: box.width, height: box.height },
      };
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
"""


def _assert_boxes_match(
    actual: Mapping[str, float], expected: Mapping[str, float], tolerance: float, what: str
) -> None:
    for key in ("x", "y", "width", "height"):
        assert abs(actual[key] - expected[key]) <= tolerance, f"{what}: {actual} is not {expected}"


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcomes_character_flies_out_of_the_chat_into_the_floating_avatar(
    tmp_path: Path, page: Page
) -> None:
    """On a desktop whose avatar floats over the windows as the agent's character, the avatar stays out of sight
    while the first-run chat's welcome plays. After the last message the chat stops drawing its character as the
    desktop draws one in the same spot, which flies into the avatar; the avatar shows again once it has landed, and
    the welcome is left drawn whole, the chat's picture beside its first message."""
    with running_workspace(tmp_path, is_chat_pinned=True) as server:
        main_chat_id = _open_first_run_chat_past_the_provider_page(page, server)
        chat = _chat(page, main_chat_id)
        frame = _wait_for_the_welcomes_messages(page, main_chat_id)
        expect(chat.locator("[data-welcome-character]")).to_have_css("visibility", "visible", timeout=15000)
        page.evaluate(_RECORD_THE_AVATARS_FLIGHT_JS)
        frame.evaluate(_RECORD_WHERE_THE_WELCOMES_CHARACTER_WAS_LAST_SEEN_JS)

        page.wait_for_function("() => window.__avatarFlight !== null", timeout=30000)
        frames = page.evaluate("() => window.__avatarFlight")
        flown = [index for index, recorded in enumerate(frames) if recorded["flier"] is not None]
        assert flown, "the desktop never flew the character"
        assert all(recorded["isAvatarHidden"] for recorded in frames[: flown[-1] + 1]), (
            "the avatar showed while the welcome's character was still in the chat or on its way"
        )
        assert not frames[-1]["isAvatarHidden"], "the avatar did not show once the character landed"
        landed = frames[-1]["avatar"]
        _assert_boxes_match(frames[flown[-1]]["flier"], landed, 2, "the flight did not end on the avatar")

        # The chat's character was last seen where the flight set off from, in the shell's viewport.
        last_seen = frame.evaluate("() => window.__welcomeCharacterLastSeen")
        inner_frame = _box(_chat_root(page).locator(f'iframe.chat-root-frame[data-chat-id="{main_chat_id}"]'))
        set_off_from = {
            "x": inner_frame["left"] + last_seen["box"]["x"],
            "y": inner_frame["top"] + last_seen["box"]["y"],
            "width": last_seen["box"]["width"],
            "height": last_seen["box"]["height"],
        }
        _assert_boxes_match(frames[flown[0]]["flier"], set_off_from, 3, "the flight did not set off from the chat")
        assert abs(last_seen["at"] - frames[flown[0]]["at"]) <= 150, (
            "the chat's character was not let go of as the desktop's took off"
        )
        _assert_the_welcome_is_drawn_whole(chat)


# Installed before the chat page's scripts run: once the welcome's character first shows, records whether a message
# of the welcome, the agent's name, its face or a line of suggestions under a message was shown at any moment before
# that, into ``window.__welcomeShownBeforeItsCharacter``.
_RECORD_WHETHER_THE_WELCOME_SHOWS_BEFORE_ITS_CHARACTER_SCRIPT = """
(() => {
  const isShown = (element) => {
    const style = getComputedStyle(element);
    return style.visibility !== 'hidden' && style.opacity !== '0';
  };
  let wasShown = false;
  const observer = new MutationObserver(() => {
    const character = document.querySelector('[data-welcome-character]');
    if (character !== null && isShown(character)) {
      window.__welcomeShownBeforeItsCharacter = wasShown;
      observer.disconnect();
      return;
    }
    const parts = document.querySelectorAll(
      '.message-assistant, [data-machine-header], .machine-face, .answered-reply-suggestions',
    );
    if ([...parts].some(isShown)) wasShown = true;
  });
  observer.observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'style'] });
})();
"""


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcome_is_held_on_a_page_the_chat_list_has_not_reached(tmp_path: Path, page: Page) -> None:
    """The chat list reaches a page over its socket, and can come after the transcript the page fetches. Here it
    never comes: the page's socket opens on nothing. The first-run chat's page still plays its welcome, knowing from
    its own document which chat it shows, and draws nothing of the welcome before the character appears. It draws no
    line of suggestions under the welcome either, though it cannot tell that the chat's turn is done."""
    page.add_init_script(_RECORD_WHETHER_THE_WELCOME_SHOWS_BEFORE_ITS_CHARACTER_SCRIPT)
    page.route_web_socket("**/api/ws", lambda _socket: None)
    with running_workspace(tmp_path) as server:
        manager = server.chat_state.agent_manager
        main_chat_id = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id
        finish_provider_step(manager.chat_files_root)

        page.goto(f"{server.chat_url}/{main_chat_id}")

        expect(page.locator(".message-assistant")).to_have_count(len(_WELCOME_MESSAGE_STARTS), timeout=45000)
        expect(page.locator("[data-welcome-character]")).to_have_css("visibility", "visible", timeout=15000)
        assert page.evaluate("() => window.__welcomeShownBeforeItsCharacter") is False
        expect(page.locator(".answered-reply-suggestions")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcome_is_never_staged_under_reduced_motion_or_on_a_page_that_finds_it_played(
    tmp_path: Path, page: Page
) -> None:
    """Under reduced motion the first-run chat's welcome does not play: the page never stages it, drawing its three
    messages, the agent's name and its face whole, with the start suggestions open. The welcome is then over for
    good, so a page opened again with motion allowed never stages it either."""
    page.emulate_media(reduced_motion="reduce")
    with running_workspace(tmp_path) as server:
        main_chat_id = _open_first_run_chat_past_the_provider_page(page, server)
        chat = _chat(page, main_chat_id)

        frame = _record_whether_the_welcome_is_staged(page, main_chat_id)
        _assert_the_welcome_is_drawn_whole(chat)
        assert frame.evaluate("() => window.__welcomeStaged") is False, "the welcome played under reduced motion"
        assert frame.evaluate(f"() => localStorage.getItem('first-run-welcome-played:{main_chat_id}')") is not None
        page.screenshot(path=str(tmp_path / "1-welcome-reduced-motion.png"))

        page.emulate_media(reduced_motion="no-preference")
        page.reload()
        frame = _record_whether_the_welcome_is_staged(page, main_chat_id)
        _assert_the_welcome_is_drawn_whole(chat)
        assert frame.evaluate("() => window.__welcomeStaged") is False, "the welcome played again after a reload"
        page.screenshot(path=str(tmp_path / "2-welcome-revisited.png"))


# Run in the shell's document while the first run's cover is up: records when the cover leaves it.
_RECORD_WHEN_THE_COVER_LEAVES_JS = """
() => {
  new MutationObserver((_records, observer) => {
    if (document.getElementById('first-run-cover') !== null) return;
    window.__coverLeftAt = Date.now();
    observer.disconnect();
  }).observe(document, { childList: true, subtree: true });
}
"""

# Run in a chat page before its welcome plays: records when the welcome's character is first drawn, and when a
# suggestion pill first is.
_RECORD_WHEN_THE_WELCOME_AND_A_PILL_ARE_DRAWN_JS = """
() => {
  new MutationObserver((_records, observer) => {
    if (window.__welcomeDrawnAt === undefined && document.querySelector('[data-welcome-character]') !== null) {
      window.__welcomeDrawnAt = Date.now();
    }
    if (document.querySelector('.suggestion-pill') === null) return;
    window.__pillDrawnAt = Date.now();
    observer.disconnect();
  }).observe(document, { childList: true, subtree: true });
}
"""

# A stand-in for the Imbue Studio chrome: it frames the shell named in its query, answers the shell's readiness by
# saying it washes the provider page's exit, and records when the shell says the step ended.
_WASHING_CHROME_PAGE = """<!doctype html>
<body style="margin: 0">
<iframe id="workspace" style="border: 0; width: 100vw; height: 100vh"></iframe>
<script>
  const frame = document.getElementById("workspace");
  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow) return;
    if (event.data.type === "minds:workspace-ready") {
      frame.contentWindow.postMessage(
        { type: "minds:embedder-capabilities", canPopOut: false, washesFirstRunExit: true },
        "*",
      );
    }
    if (event.data.type === "minds:first-run-provider-step" && event.data.isPending === false) {
      window.__providerStepEndedAt = Date.now();
    }
  });
  frame.src = new URLSearchParams(window.location.search).get("workspace");
</script>
</body>
"""

# The shell and a chat page each hear of the provider step's end by themselves, a moment apart: far less than the
# time a washing chrome has the shell keep the provider page up.
_HEARD_APART_MS = 250


def _washing_chrome_app() -> Flask:
    app = Flask("washing-chrome")
    app.add_url_rule("/", view_func=lambda: _WASHING_CHROME_PAGE)
    return app


def _leave_the_provider_page_over_the_first_run_chat(
    page: Page, server: RunningWorkspace, shell: Frame, main_chat_id: str
) -> float:
    """With the first-run chat on screen under the provider page, which holds its welcome and with it the start
    suggestions, press Next, and see the welcome play no sooner than the page leaves the shell's document and the
    suggestions rise after it. Returns when the page left, in epoch milliseconds."""
    client_id = shell.evaluate("() => localStorage.getItem('si-client-id')")
    _post_chat_json(server, "/api/focus-chat", {"type": "minds:focus-chat", "client_id": client_id})
    cover = shell.locator("#first-run-cover")
    next_button = cover.content_frame.locator("#first-run-next")
    expect(next_button).to_be_visible(timeout=30000)
    chat = _chat_frame(page, main_chat_id)
    expect(chat.locator(".message-assistant").last).to_contain_text("How do you want to start?", timeout=45000)
    expect(chat.locator("[data-welcome-character]")).to_have_count(0)
    expect(chat.locator(".suggestion-pill")).to_have_count(0)
    shell.evaluate(_RECORD_WHEN_THE_COVER_LEAVES_JS)
    chat.evaluate(_RECORD_WHEN_THE_WELCOME_AND_A_PILL_ARE_DRAWN_JS)

    next_button.click()

    expect(cover).to_have_count(0, timeout=15000)
    _assert_the_welcome_is_drawn_whole(chat)
    cover_left_at = shell.evaluate("() => window.__coverLeftAt")
    welcome_drawn_at = chat.evaluate("() => window.__welcomeDrawnAt")
    pill_drawn_at = chat.evaluate("() => window.__pillDrawnAt")
    assert welcome_drawn_at is not None, "the welcome never played"
    assert welcome_drawn_at >= cover_left_at - _HEARD_APART_MS, "the welcome played under the provider page"
    assert pill_drawn_at > welcome_drawn_at, "a suggestion was drawn ahead of the welcome"
    return cover_left_at


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcome_waits_out_a_chrome_washing_the_provider_pages_exit(tmp_path: Path, page: Page) -> None:
    """Under a chrome that washes the provider page's exit, the shell keeps the page up after the owner leaves it,
    for the chrome's colour to cover the window, and the first-run chat under it plays its welcome only once the
    page is down."""
    with running_workspace(tmp_path, is_chat_pinned=True) as server, serve_app(_washing_chrome_app()) as chrome:
        manager = server.chat_state.agent_manager
        main_chat_id = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id
        page.goto(f"{chrome.http_url}/?" + urllib.parse.urlencode({"workspace": f"{server.shell_url}/"}))
        shell = page.frame_locator("#workspace")
        expect(shell.locator(f'[data-desktop-id="{_HOME_DESKTOP_ID}"]')).to_be_visible(timeout=15000)
        shell_frame = next(frame for frame in page.frames if frame.url.startswith(f"{server.shell_url}/"))

        cover_left_at = _leave_the_provider_page_over_the_first_run_chat(page, server, shell_frame, main_chat_id)

        step_ended_at = page.evaluate("() => window.__providerStepEndedAt")
        assert cover_left_at - step_ended_at > _HEARD_APART_MS, "the wash did not keep the page up"


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcome_plays_as_the_provider_page_is_left_and_its_suggestions_stay_past_the_agents_create(
    tmp_path: Path, page: Page
) -> None:
    """The first-run chat is on screen under the first run's provider page: it plays no welcome and shows no start
    suggestions while the page is up, and plays the welcome as the owner leaves the page and the shell takes it
    down, the suggestions rising once it is done. Leaving the page also creates the chat's agent; once the create is
    done and the chat lists the agent, idle with no turn taken, the suggestions are still open."""
    with running_workspace(tmp_path, is_chat_pinned=True) as server:
        manager = server.chat_state.agent_manager
        main_chat_id = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id
        _land(page, server)
        _leave_the_provider_page_over_the_first_run_chat(page, server, page.main_frame, main_chat_id)
        chat = _chat_frame(page, main_chat_id)

        # The composer offers the source view once the chat lists its agent.
        expect(chat.get_by_role("switch", name="Source view")).to_be_visible(timeout=15000)

        expect(chat.locator(".suggestion-layer .suggestion-pill")).to_have_text(_START_LABELS)


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_welcome_plays_as_the_provider_page_is_left_while_the_chat_pages_read_of_the_accounts_is_slow(
    tmp_path: Path, page: Page
) -> None:
    """The shell takes the provider page down on the word of the frame the owner left it in, and the first-run chat
    under it hears that same word, so its welcome plays as the page comes down however long the chat page's own read
    of the accounts takes to say the step ended. Waiting for that read would leave the welcome on screen whole from
    the page's going until the read came back, then take it away to play it."""
    with running_workspace(tmp_path, is_chat_pinned=True) as server:
        manager = server.chat_state.agent_manager
        main_chat_id = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id
        _land(page, server)
        held_reads: list[Route] = []
        is_step_left = False

        def hold_the_reads_after_the_step(route: Route) -> None:
            nonlocal is_step_left
            if route.request.method == "POST":
                is_step_left = True
            if is_step_left and route.request.method == "GET":
                held_reads.append(route)
            else:
                route.continue_()

        page.route(
            re.compile(r".*/api/(accounts|first-run/provider-step/done)(\?.*)?$"), hold_the_reads_after_the_step
        )

        _leave_the_provider_page_over_the_first_run_chat(page, server, page.main_frame, main_chat_id)

        assert held_reads, "no page read the accounts again after the owner left the provider page"
        for route in held_reads:
            route.continue_()


@pytest.mark.timeout(90, func_only=False)
def test_a_picker_in_the_agents_reply_toggles_its_labels_in_the_draft_and_points_at_send_once(
    e2e_server: RunningWorkspace, page: Page, tmp_path: Path
) -> None:
    """A reply that carries a picker's tag draws the picker in its place. A pill puts its label in the composer and
    takes it out again; the first category picked points a coach mark at the send button, once per workspace; and
    a picker in a reply that has been answered takes no more clicks."""
    state = e2e_server.chat_state
    manager = state.agent_manager
    agent = manager.get_agent_by_id(FIXTURE_AGENT_ID)
    assert agent is not None
    seed_agent_state(
        manager,
        FIXTURE_AGENT_ID,
        name=agent.name,
        state="WAITING",
        labels=agent.labels,
        activity_state=ActivityState.IDLE,
    )
    _open_fixture_chat(page, e2e_server)
    chat = _chat(page)
    expect(chat.locator(".message-assistant").first).to_contain_text("Hello! How can I help you?")

    asked = [{"type": "text", "text": "**What do you want to use this Studio for?**\n\n<studio_category_picker/>"}]
    with open(e2e_server.session_file, "a") as handle:
        handle.write(json.dumps(assistant_record("picker-a-1", "2026-01-01T00:02:00Z", asked, "end_turn")) + "\n")
    categories = chat.locator('[data-studio-picker="category"]')
    expect(categories.locator(".studio-picker-pill")).to_have_count(24, timeout=15000)
    expect(categories.locator(".studio-picker-heading")).to_have_text(["Work", "Life", "Creative"])
    textarea = chat.locator(".message-input-textbox")
    send_button = chat.locator(".message-input-send-button")
    hint = chat.locator(".coach-mark")

    categories.get_by_role("button", name="Money", exact=True).click()
    categories.get_by_role("button", name="Sales", exact=True).click()

    expect(textarea).to_have_value("Money, Sales, ")
    expect(categories.get_by_role("button", name="Money", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(hint).to_have_count(1)
    expect(hint).to_contain_text("Click this button to send your message")
    hint_box, send_box = _box(hint), _box(send_button)
    assert hint_box["left"] <= (send_box["left"] + send_box["right"]) / 2 <= hint_box["right"]
    assert hint_box["bottom"] <= send_box["top"] or hint_box["top"] >= send_box["bottom"]
    wait_until_true(
        lambda: state.chat_settings.read().is_picker_send_hint_shown, 10, "the hint's recording in the chat settings"
    )
    page.screenshot(path=str(tmp_path / "category-picker.png"))

    hint.get_by_role("button", name="Got it").click()
    categories.get_by_role("button", name="Money", exact=True).click()
    categories.get_by_role("button", name="Health", exact=True).click()

    expect(textarea).to_have_value("Sales, Health, ")
    expect(hint).to_have_count(0)

    _append_user_turn(e2e_server.session_file, "picker-u-1", "Sales, Health, ")
    apps = [{"type": "text", "text": "**Which apps do you use most?**\n\n<studio_connector_picker/>"}]
    with open(e2e_server.session_file, "a") as handle:
        handle.write(json.dumps(assistant_record("picker-a-2", "2026-01-01T00:03:00Z", apps, "end_turn")) + "\n")
    connectors = chat.locator('[data-studio-picker="connector"]')
    expect(connectors.locator(".studio-picker-pill")).to_have_count(16, timeout=15000)
    expect(categories.get_by_role("button", name="Money", exact=True)).to_be_disabled()
    gmail = connectors.get_by_role("button", name="Gmail", exact=True)
    expect(gmail).to_be_enabled()
    wait_until_true(
        lambda: gmail.locator("img").evaluate("image => image.complete && image.naturalWidth > 0") is True,
        10,
        "the Gmail mark's load",
    )

    textarea.fill("")
    gmail.click()

    expect(textarea).to_have_value("Gmail, ")
    page.screenshot(path=str(tmp_path / "connector-picker.png"))


@pytest.mark.timeout(60, func_only=False)
def test_composer_bar_survives_a_shorter_window(e2e_server: RunningWorkspace, page: Page) -> None:
    """A browser window that gets shorter keeps the whole composer on screen.

    The chat's window is positioned in pixels off the backdrop, and its page is laid over it, so a
    row that grows with the viewport but cannot shrink back would leave the chat laid out at the old
    height with the model bar below the bottom edge. The window is maximized first, so its page is
    the whole backdrop.
    """
    page.set_viewport_size({"width": 1200, "height": 900})
    _open_fixture_chat(page, e2e_server)
    page.locator("[data-window-id] [data-drag-handle]").dblclick()
    expect(page.locator("[data-window-id]")).to_have_attribute("data-window-state", "MAXIMIZED")

    under_bar = _chat(page).locator(".composer-under-bar")
    expect(under_bar).to_be_visible(timeout=15000)

    page.set_viewport_size({"width": 1200, "height": 848})
    expect(under_bar).to_be_visible()
    wait_for(
        lambda: _chat_frame(page).eval_on_selector(
            ".composer-under-bar", "e => e.getBoundingClientRect().bottom <= window.innerHeight"
        ),
        timeout=10.0,
        error_message="the composer's model bar stayed below the bottom of the shortened window",
    )


def _box(locator: Locator) -> dict[str, float]:
    box = locator.bounding_box()
    assert box is not None, f"{locator} is not laid out"
    return {"left": box["x"], "top": box["y"], "right": box["x"] + box["width"], "bottom": box["y"] + box["height"]}


# A room titled Lounge, as the chat app makes once someone besides the owner is in the workspace.
_LOUNGE_ID = "agent-10e510e510e510e510e510e510e510e5"
_LOUNGE_ROW_HINT_TEXT = (
    "The Lounge is a room for chatting with the other people in this workspace. "
    "Messages here don't go to an agent unless you @mention one."
)
_LOUNGE_COMPOSER_HINT_TEXT = "Type @ to mention a person or an agent. An agent only replies when mentioned."
# What this browser records of the Lounge's hints, the row's then the composer's (``models/loungeHints.ts``).
_LOUNGE_HINT_KEYS = ["chat-lounge-row-hint-seen", "chat-lounge-composer-hint-seen"]
_LOUNGE_HINTS_SEEN_JS = "(keys) => keys.map((key) => localStorage.getItem(key) !== null)"
_FORGET_LOUNGE_HINTS_JS = "(keys) => keys.forEach((key) => localStorage.removeItem(key))"


@pytest.mark.timeout(90, func_only=False)
def test_the_lounge_is_explained_once_at_its_row_and_once_at_its_composer(tmp_path: Path, page: Page) -> None:
    """The first sight of the chat list with the Lounge in it points a coach mark at the Lounge's row, and opening
    the Lounge points one at its composer, which goes when something is typed. A browser that opens the Lounge before
    it has seen the list is shown the composer's alone, and is not owed the row's afterwards."""
    with _running_e2e_server(tmp_path, additional_agents=[(_LOUNGE_ID, "Lounge")]) as server:
        seed_agent_state(server.chat_state.agent_manager, _LOUNGE_ID, name="Lounge", harness=HarnessType.ROOM)
        _open_fixture_chat(page, server)
        chat_root = _chat_root(page)
        lounge_row = chat_root.locator(f'.chat-rail-row[data-chat-id="{_LOUNGE_ID}"]')
        row_hint = chat_root.locator(".coach-mark")

        expect(row_hint.locator(".coach-mark-text")).to_have_text(_LOUNGE_ROW_HINT_TEXT, timeout=15000)
        hint_box, row_box = _box(row_hint), _box(lounge_row)
        assert hint_box["top"] >= row_box["bottom"] or hint_box["bottom"] <= row_box["top"], (hint_box, row_box)
        assert _chat_frame(page).evaluate(_LOUNGE_HINTS_SEEN_JS, _LOUNGE_HINT_KEYS) == [True, False]
        page.screenshot(path=str(tmp_path / "lounge-row-hint.png"))

        lounge_row.click()

        lounge = _chat(page, _LOUNGE_ID)
        composer_hint = lounge.locator(".coach-mark")
        textbox = lounge.locator(".message-input-textbox")
        expect(composer_hint.locator(".coach-mark-text")).to_have_text(_LOUNGE_COMPOSER_HINT_TEXT, timeout=15000)
        expect(row_hint).to_have_count(0)
        assert _box(composer_hint)["bottom"] <= _box(textbox)["top"]
        assert _chat_frame(page).evaluate(_LOUNGE_HINTS_SEEN_JS, _LOUNGE_HINT_KEYS) == [True, True]
        page.screenshot(path=str(tmp_path / "lounge-composer-hint.png"))

        textbox.press_sequentially("@")

        expect(lounge.locator("[data-mention-popover]")).to_be_visible()
        expect(composer_hint).to_have_count(0)

        # Another browser, which opens the Lounge first: the root at the chat app's own URL, with nothing recorded.
        _chat_frame(page).evaluate(_FORGET_LOUNGE_HINTS_JS, _LOUNGE_HINT_KEYS)
        page.goto(f"{server.chat_url}{chat_root_path(ChatId(_LOUNGE_ID))}")
        lounge = _shown_chat_of_root(page)

        expect(lounge.locator(".coach-mark .coach-mark-text")).to_have_text(_LOUNGE_COMPOSER_HINT_TEXT, timeout=15000)
        assert page.evaluate(_LOUNGE_HINTS_SEEN_JS, _LOUNGE_HINT_KEYS) == [True, True]
        expect(page.locator(".coach-mark")).to_have_count(0)

        lounge.locator(".coach-mark").get_by_role("button", name="Got it").click()
        page.locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]').click()

        expect(_shown_chat_of_root(page).locator(".message-list").first).to_be_visible(timeout=15000)
        expect(page.locator(".coach-mark")).to_have_count(0)


@pytest.mark.timeout(60, func_only=False)
def test_composer_buttons_move_under_text_that_wraps(e2e_server: RunningWorkspace, page: Page) -> None:
    """Text that fits on one line sits between the composer's + button and its send button. Text that
    needs a second line, by wrapping or by a line break, gets the composer's full width, with the + at the
    bottom left and send at the bottom right under it, and they come back beside it once the text fits on
    one line again."""
    page.set_viewport_size({"width": 1200, "height": 900})
    _open_fixture_chat(page, e2e_server)
    chat = _chat(page)
    textarea = chat.locator(".message-input-textbox")
    expect(textarea).to_be_visible(timeout=15000)
    row = chat.locator(".message-input-row")
    toolbar = chat.locator(".message-input-toolbar")
    add = chat.locator(".message-input-add-button")

    def assert_buttons_beside_text() -> None:
        expect(row).not_to_have_attribute("data-stacked", "")
        text_box, toolbar_box, add_box = _box(textarea), _box(toolbar), _box(add)
        assert toolbar_box["left"] >= text_box["right"] - 1
        assert add_box["right"] <= text_box["left"] + 1
        assert toolbar_box["top"] < text_box["bottom"]
        assert add_box["top"] < text_box["bottom"]

    def assert_buttons_under_text() -> None:
        expect(row).to_have_attribute("data-stacked", "")
        row_box, text_box = _box(row), _box(textarea)
        toolbar_box, add_box = _box(toolbar), _box(add)
        assert text_box["right"] - text_box["left"] >= row_box["right"] - row_box["left"] - 1
        for button_box in (toolbar_box, add_box):
            assert button_box["top"] >= text_box["bottom"] - 1
            assert abs(button_box["bottom"] - row_box["bottom"]) <= 1
        assert abs(toolbar_box["right"] - row_box["right"]) <= 1
        assert abs(add_box["left"] - row_box["left"]) <= 1

    textarea.fill("short message")
    assert_buttons_beside_text()

    textarea.fill("a long message that wraps " * 20)
    assert_buttons_under_text()

    textarea.fill("first line\nsecond line")
    assert_buttons_under_text()

    textarea.fill("short message")
    assert_buttons_beside_text()


@pytest.mark.timeout(60, func_only=False)
def test_composer_plus_opens_a_menu_whose_attach_files_opens_the_file_picker(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """The composer's + opens a menu above the composer's box, its icons lined up under the + glyph, and still
    clear of the box once the + has moved under text that runs to several lines. It offers Connect your data, then
    Attach files, which opens the file picker. A keyboard opens it on its first row, and Escape closes it with focus
    back on the +."""
    page.set_viewport_size({"width": 1200, "height": 900})
    _open_fixture_chat(page, e2e_server)
    chat = _chat(page)
    add = chat.locator(".message-input-add-button")
    expect(add).to_be_visible(timeout=15000)
    expect(add).to_have_attribute("aria-label", "Add")

    add.click()
    menu = chat.locator(".composer-add-menu")
    expect(menu).to_be_visible()
    expect(add).to_have_attribute("aria-expanded", "true")
    rows = menu.locator("[data-menu-row]")
    expect(rows).to_have_text(["Connect your data", "Attach files"])
    connect = menu.locator('[data-menu-row="connect-data"]')
    attach = menu.locator('[data-menu-row="attach-files"]')
    composer_box = chat.locator(".message-input-box")
    add_box, menu_box = _box(add), _box(menu)
    assert menu_box["bottom"] <= _box(composer_box)["top"]
    for row in (connect, attach):
        icon_box = _box(row.locator("svg"))
        assert abs((icon_box["left"] + icon_box["right"]) / 2 - (add_box["left"] + add_box["right"]) / 2) <= 1

    page.keyboard.press("Escape")
    chat.locator(".message-input-textbox").fill("one\ntwo\nthree")
    expect(chat.locator(".message-input-row")).to_have_attribute("data-stacked", "")
    add.click()
    expect(menu).to_be_visible()
    assert _box(menu)["bottom"] <= _box(composer_box)["top"]
    page.keyboard.press("Escape")
    chat.locator(".message-input-textbox").fill("")
    add.click()
    expect(menu).to_be_visible()

    with page.expect_file_chooser() as chooser:
        attach.click()
    assert chooser.value.is_multiple()
    expect(menu).to_have_count(0)

    add.press("Enter")
    expect(connect).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    expect(add).to_be_focused()


@pytest.mark.timeout(60, func_only=False)
def test_the_composer_menus_connect_your_data_asks_the_chats_agent_for_help_connecting_data(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """Connect your data in the composer's + menu closes the menu and sends the chat's agent "Can you help me
    connect my data?" as the user's message."""
    messenger = e2e_server.chat_state.agent_manager._messenger
    assert isinstance(messenger, RecordingMngrMessenger)
    _open_fixture_chat(page, e2e_server)
    chat = _chat(page)
    add = chat.locator(".message-input-add-button")
    expect(add).to_be_visible(timeout=15000)
    add.click()

    chat.locator('.composer-add-menu [data-menu-row="connect-data"]').click()

    expect(chat.locator(".composer-add-menu")).to_have_count(0)
    wait_for(lambda: (FIXTURE_AGENT_ID, _CONNECT_DATA_REQUEST_TEXT) in messenger.sent, timeout=10.0)
    assert len(messenger.sent) == 1
    expect(chat.locator(".message-input-textbox")).to_have_value("")


_TOOL_CALL_SESSION_EVENTS: list[dict[str, Any]] = [
    {
        "type": "user",
        "uuid": "uuid-tc-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {"role": "user", "content": "Read test.txt"},
    },
    {
        "type": "assistant",
        "uuid": "uuid-tc-2",
        "timestamp": "2026-01-01T00:00:01Z",
        "message": {
            "role": "assistant",
            "model": "claude-opus-4-6",
            "content": [
                {"type": "text", "text": "Let me read that file."},
                {
                    "type": "tool_use",
                    "id": "toolu_tc1",
                    "name": "Read",
                    "input": {"file_path": "/tmp/project/test.txt"},
                },
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    },
    {
        "type": "user",
        "uuid": "uuid-tc-3",
        "timestamp": "2026-01-01T00:00:02Z",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "toolu_tc1", "content": "file contents here"}],
        },
    },
]


@pytest.mark.timeout(60, func_only=False)
def test_tool_calls_render_as_inline_chips(tmp_path: Path, page: Page) -> None:
    """A turn's tool calls render as a row of chips; picking one opens its detail below."""
    with _running_e2e_server(tmp_path, session_events=_TOOL_CALL_SESSION_EVENTS) as server:
        _open_fixture_chat(page, server)

        expect(_chat(page).locator(".message-assistant").first).to_be_visible(timeout=15000)
        chip = _chat(page).locator(".tool-chip").first
        expect(chip).to_be_visible(timeout=10000)
        # The chip says what the call DID, not which tool ran it: a past-tense verb
        # and the file it acted on, so a row of them can be told apart.
        expect(chip.locator(".tool-chip-verb")).to_have_text("read")
        expect(chip.locator(".tool-chip-target")).to_contain_text("test.txt")

        # Nothing is open until the reader picks a chip -- the row is a list to
        # scan, and the payload behind it is fetched on demand.
        expect(_chat(page).locator(".tool-chip-detail")).to_have_count(0)
        chip.click()
        detail = _chat(page).locator(".tool-chip-detail").first
        expect(detail).to_be_visible()
        expect(detail).to_contain_text("file contents here")

        # Picking it again puts it away.
        chip.click()
        expect(_chat(page).locator(".tool-chip-detail")).to_have_count(0)


# A line of intent, a tool call, a background task's report, a finished step, and the closing reply below the timeline.
_STEPPED_TURN_SESSION_EVENTS: list[dict[str, Any]] = [
    user_record("uuid-st-1", "2026-01-01T00:00:00Z", "Install the update"),
    assistant_record(
        "uuid-st-2",
        "2026-01-01T00:00:01Z",
        [
            {"type": "text", "text": "Checks all passed. Installing now."},
            {"type": "tool_use", "id": "toolu_st1", "name": "Read", "input": {"file_path": "/tmp/project/notes.txt"}},
        ],
        "tool_use",
    ),
    tool_result_record("uuid-st-3", "2026-01-01T00:00:02Z", "toolu_st1", "notes"),
    user_record(
        "uuid-st-3b",
        "2026-01-01T00:00:02.5Z",
        "<background-task-report>\n<summary>Wait for the update's background agent (finished)</summary>\n"
        "A command you started with run_in_background.py has exited.\nExit code: 0\n</background-task-report>",
    ),
    assistant_record(
        "uuid-st-4",
        "2026-01-01T00:00:03Z",
        [
            {
                "type": "tool_use",
                "id": "toolu_st2",
                "name": "Bash",
                "input": {"command": 'tk close ws-step-a1b2 "Installed the update."'},
            }
        ],
        "tool_use",
    ),
    tool_result_record(
        "uuid-st-5",
        "2026-01-01T00:00:04Z",
        "toolu_st2",
        "Updated ws-step-a1b2 -> closed\n"
        "tk-step ws-step-a1b2 title: Install the update\n"
        "tk-step ws-step-a1b2 summary: Installed the update.",
    ),
    assistant_record(
        "uuid-st-6",
        "2026-01-01T00:00:05Z",
        [{"type": "text", "text": "Your workspace is on the new version."}],
        "end_turn",
    ),
]


@pytest.mark.timeout(60, func_only=False)
def test_a_stretch_of_the_agents_output_is_prose_bubbles_and_work_on_one_line(tmp_path: Path, page: Page) -> None:
    """A stretch of the agent's output sits under one header, beside the agent's face: each message's prose a bubble
    of its own, and its tool calls, system notices and step timeline on the bubbles' text edge between them, threaded
    by one line through the chip icons, ticks and bullets that never crosses a bubble."""
    with _running_e2e_server(tmp_path, session_events=_STEPPED_TURN_SESSION_EVENTS) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        bubbles = chat.locator("[data-machine-bubble]")
        expect(bubbles).to_have_count(2, timeout=15000)
        expect(bubbles.nth(0)).to_have_text("Checks all passed. Installing now.")
        expect(bubbles.nth(1)).to_have_text("Your workspace is on the new version.")
        expect(chat.locator("[data-machine-header]")).to_have_count(1)
        expect(chat.locator(".agent-rail-segment")).to_have_count(4)

        face = _box(chat.locator(".machine-face"))
        first = _box(bubbles.nth(0))
        assert face["right"] - face["left"] == 24, "the agent's face is not 24px wide"
        assert abs(face["top"] - first["top"]) <= 1, "the agent's face is not level with its first bubble"
        assert first["left"] > face["right"], "the agent's bubble starts under its face, not beside it"
        assert bubbles.nth(0).evaluate("b => getComputedStyle(b).borderTopLeftRadius") == "4px"
        assert bubbles.nth(1).evaluate("b => getComputedStyle(b).borderTopLeftRadius") == "16px"
        for selector in (".tool-chip-group", ".message-notice", ".pv-tl-bullet"):
            expect(chat.locator(f"[data-machine-bubble] {selector}")).to_have_count(0)

        text_edge = first["left"] + 16
        marks = (
            ("the tool call's icon", chat.locator(".tool-chip-icon").first),
            ("the background task's tick", chat.locator(".message-notice [data-rail-node]").first),
            ("the step's bullet", chat.locator(".pv-tl-bullet [data-rail-node]").first),
        )
        line_x = text_edge + 8
        for name, locator in marks:
            box = _box(locator)
            assert abs((box["left"] + box["right"]) / 2 - line_x) <= 1, f"{name} is not on the line"
        bubble_boxes = [_box(bubbles.nth(i)) for i in range(2)]
        for i in range(4):
            segment = _box(chat.locator(".agent-rail-segment").nth(i))
            assert abs((segment["left"] + segment["right"]) / 2 - line_x) <= 1, "a line segment is off the text edge"
            for bubble in bubble_boxes:
                assert segment["bottom"] <= bubble["top"] + 0.5 or segment["top"] >= bubble["bottom"] - 0.5, (
                    "the line runs through a bubble"
                )


def _text_line(uuid: str, timestamp: str, text: str) -> dict[str, Any]:
    return assistant_record(uuid, timestamp, [{"type": "text", "text": text}], "tool_use")


def _question_mid_task_session(question_line: dict[str, Any]) -> list[dict[str, Any]]:
    """The shape of a real Opus run: asked mid-task, the agent moves a step and looks it up before answering."""
    return [
        user_record("uuid-mt-1", "2026-01-01T00:00:00Z", "Summarize each app, one at a time"),
        bash_call_record("uuid-mt-2", "2026-01-01T00:00:01Z", "toolu_mt1", "tk start ws-step-chat"),
        tool_result_record(
            "uuid-mt-3",
            "2026-01-01T00:00:02Z",
            "toolu_mt1",
            "Updated ws-step-chat -> in_progress\ntk-step ws-step-chat title: Summarize the chat app",
        ),
        bash_call_record("uuid-mt-4", "2026-01-01T00:00:03Z", "toolu_mt2", "cat system/apps/chat/README.md"),
        tool_result_record("uuid-mt-5", "2026-01-01T00:00:04Z", "toolu_mt2", "readme"),
        question_line,
        bash_call_record(
            "uuid-mt-7", "2026-01-01T00:00:06Z", "toolu_mt3", "tk close ws-step-chat done; tk start ws-step-data"
        ),
        tool_result_record(
            "uuid-mt-8",
            "2026-01-01T00:00:07Z",
            "toolu_mt3",
            "Updated ws-step-chat -> closed\ntk-step ws-step-chat title: Summarize the chat app\n"
            "tk-step ws-step-chat summary: Read it\n"
            "Updated ws-step-data -> in_progress\ntk-step ws-step-data title: Summarize the data library",
        ),
        bash_call_record("uuid-mt-9", "2026-01-01T00:00:08Z", "toolu_mt4", "du -sh system/apps/*"),
        tool_result_record("uuid-mt-10", "2026-01-01T00:00:09Z", "toolu_mt4", "92K chat"),
        _text_line("uuid-mt-11", "2026-01-01T00:00:10Z", "The chat folder is the biggest, at 92 KB."),
        bash_call_record("uuid-mt-12", "2026-01-01T00:00:11Z", "toolu_mt5", "cat system/apps/datalib/README.md"),
        tool_result_record("uuid-mt-13", "2026-01-01T00:00:12Z", "toolu_mt5", "readme"),
    ]


_QUEUED_QUESTION = {
    "type": "attachment",
    "uuid": "uuid-mt-6",
    "timestamp": "2026-01-01T00:00:05Z",
    "attachment": {"type": "queued_command", "prompt": "Which app folder is the biggest?", "commandMode": "prompt"},
}

_NEW_TURN_QUESTION = user_record("uuid-mt-6", "2026-01-01T00:00:05Z", "Which app folder is the biggest?")


@pytest.mark.timeout(60, func_only=False)
def test_the_answer_to_a_question_asked_mid_task_is_a_bubble(tmp_path: Path, page: Page) -> None:
    """A question the agent took into its running turn: its answer, given after a step move and a lookup, is a
    bubble the user reads without opening a step."""
    with _running_e2e_server(tmp_path, session_events=_question_mid_task_session(_QUEUED_QUESTION)) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-user", has_text="Which app folder is the biggest?")).to_be_visible(timeout=15000)
        expect(chat.locator("[data-machine-bubble]", has_text="The chat folder is the biggest")).to_be_visible()


@pytest.mark.timeout(60, func_only=False)
def test_a_progress_line_after_a_message_that_started_a_turn_stays_in_its_step(tmp_path: Path, page: Page) -> None:
    """The same lines after a message that started a turn of its own (sent after a Stop): once the agent has moved a
    step, what it says is that step's progress, not a bubble."""
    with _running_e2e_server(tmp_path, session_events=_question_mid_task_session(_NEW_TURN_QUESTION)) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-user", has_text="Which app folder is the biggest?")).to_be_visible(timeout=15000)
        expect(chat.get_by_text("Summarize the data library", exact=True)).to_be_visible()
        expect(chat.locator("[data-machine-bubble]", has_text="The chat folder is the biggest")).to_have_count(0)


_REFUSED_CLOSE_SESSION: list[dict[str, Any]] = [
    user_record("uuid-rc-1", "2026-01-01T00:00:00Z", "Summarize each app; tell me anything surprising"),
    bash_call_record("uuid-rc-2", "2026-01-01T00:00:01Z", "toolu_rc1", "tk start ws-step-short"),
    tool_result_record(
        "uuid-rc-3",
        "2026-01-01T00:00:02Z",
        "toolu_rc1",
        "Updated ws-step-short -> in_progress\ntk-step ws-step-short title: Read the shorter write-ups",
    ),
    bash_call_record("uuid-rc-4", "2026-01-01T00:00:03Z", "toolu_rc2", "cat system/apps/datalib/README.md"),
    tool_result_record("uuid-rc-5", "2026-01-01T00:00:04Z", "toolu_rc2", "readme"),
    _text_line(
        "uuid-rc-6", "2026-01-01T00:00:05Z", "Datalib stays off by default, and its server can run shell commands."
    ),
    bash_call_record("uuid-rc-7", "2026-01-01T00:00:06Z", "toolu_rc3", "cd /repo && tk close ws-step-short done"),
    {
        "type": "user",
        "uuid": "uuid-rc-8",
        "timestamp": "2026-01-01T00:00:07Z",
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "toolu_rc3",
                    "is_error": True,
                    "content": "PreToolUse:Bash hook error: Blocked: a `tk start` / `tk close` may share its tool call "
                    "only with other tk commands",
                }
            ],
        },
    },
    bash_call_record("uuid-rc-9", "2026-01-01T00:00:08Z", "toolu_rc4", "tk close ws-step-short done"),
    tool_result_record(
        "uuid-rc-10",
        "2026-01-01T00:00:09Z",
        "toolu_rc4",
        "Updated ws-step-short -> closed\ntk-step ws-step-short title: Read the shorter write-ups\n"
        "tk-step ws-step-short summary: Read them",
    ),
    assistant_record(
        "uuid-rc-11", "2026-01-01T00:00:10Z", [{"type": "text", "text": "I wrote a summary of each app."}], "end_turn"
    ),
]


@pytest.mark.timeout(60, func_only=False)
def test_a_finding_said_before_a_refused_close_is_a_bubble(tmp_path: Path, page: Page) -> None:
    """The agent says a finding at the end of a step, then its first try at closing the step is refused (a `cd`
    before `tk close`): the refused call did no work, so the finding is a bubble, not folded into the step."""
    with _running_e2e_server(tmp_path, session_events=_REFUSED_CLOSE_SESSION) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator("[data-machine-bubble]", has_text="I wrote a summary of each app.")).to_be_visible(
            timeout=15000
        )
        expect(chat.locator("[data-machine-bubble]", has_text="Datalib stays off by default")).to_be_visible()


@pytest.mark.timeout(60, func_only=False)
def test_live_stream_delivers_new_events(e2e_server: RunningWorkspace, page: Page) -> None:
    """New events written to the session file appear in the UI as they stream in."""
    _open_fixture_chat(page, e2e_server)
    expect(_chat(page).locator(".message-user").first).to_be_visible(timeout=15000)

    new_event = {
        "type": "user",
        "uuid": "uuid-new-1",
        "timestamp": "2026-01-01T00:01:00Z",
        "message": {"role": "user", "content": "This is a new streamed message!"},
    }
    with open(e2e_server.session_file, "a") as f:
        f.write(json.dumps(new_event) + "\n")

    expect(_chat(page).locator(".message-user", has_text="This is a new streamed message!")).to_be_visible(
        timeout=10000
    )


@pytest.mark.timeout(60, func_only=False)
def test_another_persons_turn_is_drawn_under_their_name_without_the_prefix(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """A turn a visitor sent (delivered prefixed, and annotated as theirs) is drawn on the owner's page as another
    person's: their name over the bubble, their monogram beside it, and never the prefix."""
    _open_fixture_chat(page, e2e_server)
    expect(_chat(page).locator(".message-user").first).to_be_visible(timeout=15000)

    delivered = "[from: Bob] Could you check the deploy?"
    e2e_server.chat_state.authors.record(
        ChatId(FIXTURE_AGENT_ID),
        new_author_annotation("msg-bob-1", ParticipantKey("user:user-bob-4471"), "Bob", delivered),
    )
    new_event = {
        "type": "user",
        "uuid": "uuid-bob-1",
        "timestamp": "2026-01-01T00:01:00Z",
        "message": {"role": "user", "content": delivered},
    }
    with open(e2e_server.session_file, "a") as f:
        f.write(json.dumps(new_event) + "\n")

    row = _chat(page).locator(".message-other", has_text="Could you check the deploy?")
    expect(row).to_be_visible(timeout=10000)
    expect(row.locator(".message-author")).to_have_text("Bob")
    expect(row.locator("[data-participant-picture]")).to_have_text("B")
    expect(row).not_to_contain_text("[from:")
    # The owner's own turns keep their side.
    expect(_chat(page).locator(".message-user").first).not_to_have_class(re.compile(r"message-other"))


# A conversation whose transcript ends with an unresolved enqueue, so the Claude queue
# populator surfaces one currently-queued message while a turn is in flight.
_QUEUED_SESSION_EVENTS: list[dict[str, Any]] = [
    {
        "type": "user",
        "uuid": "uuid-q-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {"role": "user", "content": "Kick off the big refactor"},
    },
    {
        "type": "assistant",
        "uuid": "uuid-q-2",
        "timestamp": "2026-01-01T00:00:01Z",
        "message": {
            "role": "assistant",
            "model": "claude-opus-4-6",
            "content": [{"type": "text", "text": "On it -- starting now."}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "output_tokens": 4},
        },
    },
    {
        "type": "user",
        "uuid": "uuid-q-3",
        "timestamp": "2026-01-01T00:00:03Z",
        "message": {"role": "user", "content": "Now run the tests"},
    },
    {
        "type": "queue-operation",
        "operation": "enqueue",
        "timestamp": "2026-01-01T00:00:05Z",
        "sessionId": "e2e-session-001",
        "content": "actually also update the changelog",
    },
]


@pytest.mark.timeout(60, func_only=False)
def test_queued_message_group_renders_with_actions(tmp_path: Path, page: Page) -> None:
    """A harness-queued message renders as a distinct group with the shoulder-tap action."""
    with _running_e2e_server(tmp_path, session_events=_QUEUED_SESSION_EVENTS) as server:
        _open_fixture_chat(page, server)

        expect(_chat(page).locator(".message-user", has_text="Kick off the big refactor").first).to_be_visible(
            timeout=15000
        )
        group = _chat(page).locator(".queued-group")
        expect(group).to_be_visible(timeout=15000)
        expect(_chat(page).locator(".queued-message .message-user-bubble .message-content")).to_contain_text(
            "actually also update the changelog"
        )
        expect(_chat(page).locator(".queued-header-label")).to_contain_text("Queued messages")
        flush_button = _chat(page).locator(".queued-action--flush")
        expect(flush_button).to_be_visible()
        expect(flush_button).to_contain_text("Shoulder tap")
        expect(_chat(page).locator(".queued-action--interrupt")).to_have_count(0)


@pytest.mark.timeout(60, func_only=False)
def test_another_persons_queued_message_is_drawn_under_their_name_without_the_prefix(
    tmp_path: Path, page: Page
) -> None:
    """A visitor's message the harness queued (as delivered, prefixed) is drawn on the owner's page as the turn it
    becomes will be: under their name, beside their monogram, and never with the prefix."""
    delivered = "[from: Bob] actually also update the changelog"
    events = [*_QUEUED_SESSION_EVENTS[:-1], {**_QUEUED_SESSION_EVENTS[-1], "content": delivered}]
    with _running_e2e_server(tmp_path, session_events=events) as server:
        server.chat_state.authors.record(
            ChatId(FIXTURE_AGENT_ID),
            new_author_annotation("msg-bob-1", ParticipantKey("user:user-bob-4471"), "Bob", delivered),
        )
        _open_fixture_chat(page, server)

        queued = _chat(page).locator(".queued-message", has_text="actually also update the changelog")
        expect(queued).to_be_visible(timeout=15000)
        expect(queued).to_have_class(re.compile(r"message-other"))
        # Joined to Bob's annotation: the prefix alone would name a synthetic ``name:Bob``.
        expect(queued.locator("[data-author]")).to_have_attribute("data-author", "user:user-bob-4471")
        expect(queued.locator(".message-author")).to_have_text("Bob")
        expect(queued.locator("[data-participant-picture]")).to_have_text("B")
        expect(_chat(page).locator(".queued-group")).not_to_contain_text("[from:")


@pytest.mark.timeout(60, func_only=False)
def test_chat_recovers_from_a_failed_transcript_load(tmp_path: Path, page: Page) -> None:
    """A chat whose transcript fetch failed recovers on Try again, without reloading the page."""
    with _running_e2e_server(tmp_path) as server:
        events_url = "**/api/chats/*/events"
        page.route(
            events_url,
            lambda route: route.fulfill(status=503, content_type="text/plain", body="Backend not yet available"),
        )
        _open_fixture_chat_root(page, server)

        error = _chat(page).locator(".message-list-error")
        expect(error).to_be_visible(timeout=15000)
        expect(error.locator(".failure-state-message")).to_have_text("The workspace didn't answer.")

        page.unroute(events_url)
        error.get_by_role("button", name="Try again").click()

        expect(_chat(page).locator(".message-user", has_text="Hello agent!").first).to_be_visible(timeout=15000)
        expect(_chat(page).locator(".message-list-error")).to_have_count(0)


# layout ops


def _make_long_conversation_events(pair_count: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for i in range(pair_count):
        events.append(
            {
                "type": "user",
                "uuid": f"long-u-{i}",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {"role": "user", "content": f"msg-{i}"},
            }
        )
        events.append(
            {
                "type": "assistant",
                "uuid": f"long-a-{i}",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {
                    "role": "assistant",
                    "model": "claude-opus-4-6",
                    "content": [{"type": "text", "text": f"reply-{i}"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            }
        )
    return events


def _visible_user_messages(page: Page) -> list[str]:
    return _chat_frame(page).evaluate(
        "() => Array.from(document.querySelectorAll('.message-user .message-user-bubble'))"
        ".map((e) => (e.textContent || '').trim())"
    )


def _min_message_index(messages: list[str]) -> int:
    indices = [int(m[len("msg-") :]) for m in messages if m.startswith("msg-") and m[len("msg-") :].isdigit()]
    return min(indices) if indices else -1


@pytest.mark.timeout(120, func_only=False)
def test_the_chat_window_brought_back_puts_the_keyboard_in_the_composer(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """Restoring the chat window from the taskbar, or raising it with the chat's desktop icon, leaves the keyboard
    in the shown chat's composer, so typing goes straight into it."""
    _open_fixture_chat(page, e2e_server)
    chat_frame = _chat_frame(page)

    def _is_typing_into_composer() -> bool:
        # ``hasFocus``: the page holds the keyboard, which its own active element alone does not say.
        return bool(
            chat_frame.evaluate(
                "() => document.hasFocus() && document.activeElement?.classList.contains('message-input-textbox')"
            )
        )

    wait_for(
        _is_typing_into_composer,
        timeout=15.0,
        poll_interval=0.1,
        error_message="the opened chat never took the keyboard",
    )
    entry = _taskbar_entry(page, _the_chat_window(e2e_server)["id"])

    for bring_back in (entry.click, page.locator(f'[data-shortcut="{CHAT_APP_NAME}:root"]').dblclick):
        # A click on the focused window's taskbar entry minimizes it, which takes the keyboard out of the page.
        entry.click()
        expect(entry).to_have_attribute("data-minimized", "true")
        assert not _is_typing_into_composer()

        bring_back()
        expect(entry).to_have_attribute("data-minimized", "false")
        wait_for(
            _is_typing_into_composer,
            timeout=5.0,
            poll_interval=0.1,
            error_message="the chat window came back without the keyboard in its composer",
        )
        page.keyboard.type("x")
        textbox = _chat(page).locator(".message-input-textbox")
        expect(textbox).to_have_value("x")
        textbox.fill("")


@pytest.mark.timeout(120, func_only=False)
def test_a_minimized_chat_preserves_its_scroll_window(tmp_path: Path, page: Page) -> None:
    """Minimizing a chat's window (and restoring it) must not move its loaded window.

    A minimized window's page stays mounted and keeps its size while hidden, and a message streamed
    meanwhile must not move the reader's place, then or after the restore.
    """
    events = _make_long_conversation_events(150)
    with _running_e2e_server(tmp_path, session_events=events) as server:
        _open_fixture_chat(page, server)
        _chat_frame(page).wait_for_function(
            "() => { const el = document.querySelector('.app-content'); return el && el.scrollHeight > el.clientHeight * 2; }",
            timeout=15000,
        )
        window_id = _the_chat_window(server)["id"]
        entry = _taskbar_entry(page, window_id)
        live_page = page.locator(f'iframe[data-live-page="{window_id}"]')
        expect(entry).to_have_attribute("data-focused", "true")
        page.wait_for_timeout(1000)

        _chat_frame(page).evaluate(
            "() => { const el = document.querySelector('.app-content'); el.scrollTop = el.scrollHeight - el.clientHeight - 1500; }"
        )
        page.wait_for_timeout(1000)
        before_hidden = _visible_user_messages(page)
        scroll_top_before = _chat_frame(page).evaluate("() => document.querySelector('.app-content').scrollTop")
        assert before_hidden, "expected user messages to be rendered after scrolling up"
        assert "msg-0" not in before_hidden, f"setup should not be at the start: {before_hidden[:3]}"
        anchor_message = before_hidden[0]
        assert _min_message_index(before_hidden) >= 50, f"setup should be reading mid-history: {before_hidden[:3]}"

        # A click on the focused window's taskbar entry minimizes it: the page is hidden in place, at its size.
        entry.click()
        expect(entry).to_have_attribute("data-minimized", "true")
        expect(live_page).to_be_hidden()
        assert _chat_frame(page).evaluate("() => document.querySelector('.app-content').clientHeight") > 0

        with open(server.session_file, "a") as handle:
            handle.write(
                json.dumps(
                    {
                        "type": "user",
                        "uuid": "long-u-streamed",
                        "timestamp": "2026-01-01T00:02:00Z",
                        "message": {"role": "user", "content": "streamed-while-hidden"},
                    }
                )
                + "\n"
            )
        page.wait_for_timeout(3000)

        during_hidden = _visible_user_messages(page)
        assert anchor_message in during_hidden, (
            f"hidden window lost its place: anchor {anchor_message!r} no longer rendered ({during_hidden[:3]}...)"
        )
        assert "msg-0" not in during_hidden, (
            f"hidden window jumped to the start of the conversation: {during_hidden[:3]}"
        )

        entry.click()
        expect(entry).to_have_attribute("data-minimized", "false")
        expect(live_page).to_be_visible()
        page.wait_for_timeout(1000)
        after_restore = _visible_user_messages(page)
        scroll_top_after = _chat_frame(page).evaluate("() => document.querySelector('.app-content').scrollTop")
        assert "msg-0" not in after_restore, f"after restoring the window it jumped to the start: {after_restore[:3]}"
        assert anchor_message in after_restore, (
            f"after restoring the window the reader was not returned to their place: {after_restore[:3]}"
        )
        assert abs(scroll_top_after - scroll_top_before) < 50, (
            f"scroll position drifted across minimize and restore: {scroll_top_before} -> {scroll_top_after}"
        )


_TRANSCRIPT_AT_BOTTOM_JS = (
    "() => { const el = document.querySelector('.transcript-scroll'); "
    "return el.scrollHeight - el.scrollTop - el.clientHeight <= 1; }"
)

# The transcript's largest distance from its bottom over a run of animation frames: one reading can land
# between a frame that pulls the transcript up and the pin that puts it back.
_MAX_TRANSCRIPT_BOTTOM_GAP_JS = """
async () => {
  const el = document.querySelector('.transcript-scroll');
  let maxGapPx = 0;
  for (let frame = 0; frame < 30; frame++) {
    await new Promise((resolve) => requestAnimationFrame(resolve));
    maxGapPx = Math.max(maxGapPx, el.scrollHeight - el.scrollTop - el.clientHeight);
  }
  return maxGapPx;
}
"""


# Flaky: in CI the tall composer has twice left the transcript 20-40 px short of its bottom, with the cause not
# yet found (MIND-649).
@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_the_transcript_reaches_its_bottom_whatever_the_composer_height(tmp_path: Path, page: Page) -> None:
    """A draft that grows the composer leaves the transcript at its bottom, the wheel can still reach that
    bottom, and when the composer shrinks back the transcript keeps following new messages."""
    events = _make_long_conversation_events(150)
    with _running_e2e_server(tmp_path, session_events=events) as server:
        page.set_viewport_size({"width": 1200, "height": 900})
        _open_fixture_chat(page, server)
        chat = _chat(page)
        frame = _chat_frame(page)
        frame.wait_for_function(
            "() => { const el = document.querySelector('.transcript-scroll'); "
            "return el && el.scrollHeight > el.clientHeight * 2 "
            "&& el.scrollHeight - el.scrollTop - el.clientHeight <= 1; }",
            timeout=15000,
        )
        textarea = chat.locator(".message-input-textbox")
        transcript = chat.locator(".transcript-scroll")

        textarea.fill("\n".join(f"draft line {line}" for line in range(12)))
        expect(chat.locator(".message-input-row")).to_have_attribute("data-stacked", "")
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        assert frame.evaluate(_MAX_TRANSCRIPT_BOTTOM_GAP_JS) <= 1, (
            "a tall composer pulled the transcript off its bottom"
        )
        last_reply_box = _box(chat.locator(".message-assistant", has_text="reply-149"))
        assert last_reply_box["bottom"] <= _box(chat.locator(".message-input-box"))["top"]

        transcript.hover()
        page.mouse.wheel(0, -600)
        page.wait_for_timeout(300)
        page.mouse.wheel(0, 5000)
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        assert frame.evaluate(_MAX_TRANSCRIPT_BOTTOM_GAP_JS) <= 1, "the transcript would not stay at its bottom"

        textarea.fill("")
        expect(chat.locator(".message-input-row")).not_to_have_attribute("data-stacked", "")
        with open(server.session_file, "a") as handle:
            handle.write(
                json.dumps(
                    {
                        "type": "user",
                        "uuid": "long-u-after-shrink",
                        "timestamp": "2026-01-01T00:02:00Z",
                        "message": {"role": "user", "content": "arrived-after-the-composer-shrank"},
                    }
                )
                + "\n"
            )
        expect(chat.locator(".message-user", has_text="arrived-after-the-composer-shrank")).to_be_attached(
            timeout=_TRIGGER_TIMEOUT_MS
        )
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)


# Record the transcript's distance from its bottom each time its viewport is resized, as it will be painted: the
# browser calls resize observers after layout and before paint, in the order they were created, so this one reads the
# viewport after the transcript's own observer has had its turn.
_START_RESIZE_GAP_RECORDER_JS = """
() => {
  const el = document.querySelector('.transcript-scroll');
  window.__resizeGaps = [];
  window.__resizeGapObserver = new ResizeObserver(() => {
    window.__resizeGaps.push(el.scrollHeight - el.scrollTop - el.clientHeight);
  });
  window.__resizeGapObserver.observe(el);
}
"""
_STOP_RESIZE_GAP_RECORDER_JS = "() => { window.__resizeGapObserver.disconnect(); return window.__resizeGaps; }"

# Whether the draft is scrolled all the way down: the line holding a caret at its end, and the padding under it,
# in view, once the edit's redraw has run (two animation frames later).
_DRAFT_AT_BOTTOM_AFTER_REDRAW_JS = """
async () => {
  for (let frame = 0; frame < 2; frame++) await new Promise((resolve) => requestAnimationFrame(resolve));
  const ta = document.querySelector('.message-input-textbox');
  return ta.scrollTop + ta.clientHeight >= ta.scrollHeight - 1;
}
"""


@pytest.mark.timeout(120, func_only=False)
def test_typing_a_long_draft_keeps_the_transcript_and_the_caret_in_view(tmp_path: Path, page: Page) -> None:
    """Each line the draft grows by shortens the transcript above the composer: the transcript is back at its bottom
    before that frame is painted instead of jumping up a line, and once the draft outgrows the composer the line being
    typed stays fully in view. A message arriving meanwhile leaves the draft where its reader scrolled it.
    """
    events = _make_long_conversation_events(60)
    with _running_e2e_server(tmp_path, session_events=events) as server:
        page.set_viewport_size({"width": 1000, "height": 720})
        _open_fixture_chat(page, server)
        chat = _chat(page)
        frame = _chat_frame(page)
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=15000)
        textarea = chat.locator(".message-input-textbox")
        textarea.click()

        frame.evaluate(_START_RESIZE_GAP_RECORDER_JS)
        for line in range(16):
            # One edit per line, not one key event per character: typing the draft key by key outran the test's
            # timeout in the workspace image's browser.
            page.keyboard.insert_text(f"typed line {line} " + "lorem ipsum " * 3 + "\n")
            assert frame.evaluate(_DRAFT_AT_BOTTOM_AFTER_REDRAW_JS), (
                f"the line being typed is cut off after line {line}"
            )
        frame.wait_for_function(_TRANSCRIPT_AT_BOTTOM_JS, timeout=5000)
        resize_gaps = frame.evaluate(_STOP_RESIZE_GAP_RECORDER_JS)
        assert len(resize_gaps) >= 5, f"the composer grew the transcript's viewport only {len(resize_gaps)} times"
        assert max(resize_gaps) <= 1, f"the transcript was painted off its bottom while typing: {max(resize_gaps)}px"
        assert frame.evaluate(
            "() => { const ta = document.querySelector('.message-input-textbox'); "
            "return ta.scrollHeight > ta.clientHeight; }"
        ), "the draft never outgrew the composer"

        frame.evaluate("() => { document.querySelector('.message-input-textbox').scrollTop = 40; }")
        _append_user_turn(server.session_file, "long-u-while-drafting", "arrived-while-drafting")
        expect(chat.locator(".message-user", has_text="arrived-while-drafting")).to_be_attached(
            timeout=_TRIGGER_TIMEOUT_MS
        )
        assert frame.evaluate("() => document.querySelector('.message-input-textbox').scrollTop") == 40


def _make_long_tool_conversation_events(turn_count: int) -> list[dict[str, Any]]:
    """Turns of a question, a reply with three file reads, their 30-line results, and a closing reply."""
    events: list[dict[str, Any]] = []
    for i in range(turn_count):
        tool_ids = [f"toolu_{i}_{k}" for k in range(3)]
        events.append(
            {
                "type": "user",
                "uuid": f"tool-u-{i}",
                "timestamp": "2026-01-01T00:00:00Z",
                "message": {"role": "user", "content": f"msg-{i}"},
            }
        )
        events.append(
            {
                "type": "assistant",
                "uuid": f"tool-a-{i}",
                "timestamp": "2026-01-01T00:00:01Z",
                "message": {
                    "role": "assistant",
                    "model": "claude-opus-4-6",
                    "content": [{"type": "text", "text": f"reply-{i} " + "words " * 40}]
                    + [
                        {
                            "type": "tool_use",
                            "id": tool_id,
                            "name": "Read",
                            "input": {"file_path": f"/tmp/f{tool_id}.txt"},
                        }
                        for tool_id in tool_ids
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            }
        )
        events.append(
            {
                "type": "user",
                "uuid": f"tool-r-{i}",
                "timestamp": "2026-01-01T00:00:02Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": "\n".join(f"line {n} of {tool_id}" for n in range(30)),
                        }
                        for tool_id in tool_ids
                    ],
                },
            }
        )
        events.append(
            {
                "type": "assistant",
                "uuid": f"tool-b-{i}",
                "timestamp": "2026-01-01T00:00:03Z",
                "message": {
                    "role": "assistant",
                    "model": "claude-opus-4-6",
                    "content": [{"type": "text", "text": f"done-{i}"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            }
        )
    return events


# Where each rendered message sits relative to the transcript's top edge, keyed by the message's first word.
_MESSAGE_OFFSETS_JS = """
() => {
  const el = document.querySelector('.transcript-scroll');
  const viewTop = el.getBoundingClientRect().top;
  const offsets = {};
  for (const node of document.querySelectorAll('.message-user, .message-assistant')) {
    const rect = node.getBoundingClientRect();
    if (rect.height > 0) offsets[(node.textContent || '').trim().split(/\\s+/)[0]] = rect.top - viewTop;
  }
  return offsets;
}
"""

# Whether the messages a wheel tick started from have moved by at least ``minMotionPx`` (their median motion, as
# the test measures it), or none of them is still shown.
_WHEEL_TICK_LANDED_JS = f"""
([before, minMotionPx]) => {{
  const after = ({_MESSAGE_OFFSETS_JS.strip()})();
  const motions = Object.keys(after)
    .filter((key) => key in before)
    .map((key) => after[key] - before[key])
    .sort((a, b) => a - b);
  return motions.length === 0 || motions[Math.floor(motions.length / 2)] >= minMotionPx;
}}
"""


@pytest.mark.timeout(240, func_only=False)
def test_wheeling_up_as_a_long_chat_opens_moves_the_view_one_tick_at_a_time(tmp_path: Path, page: Page) -> None:
    """Each wheel tick moves the transcript by its own distance while the rest of a long history is still being
    measured, instead of teleporting it dozens of turns up.

    Measuring the older rows shrinks the content above the view, and the browser clamps the scroll position while it
    applies that redraw. Read as the user scrolling, that clamp was added on top of the position the reader was held
    at. The race depends on when the measurements land, so the chat is opened a few times.
    """
    wheel_px = 100
    events = _make_long_tool_conversation_events(1500)
    with _running_e2e_server(tmp_path, session_events=events) as server:
        page.set_viewport_size({"width": 1200, "height": 900})
        _open_fixture_chat(page, server)
        for attempt in range(3):
            if attempt > 0:
                # Reopen the chat's page from its bottom: drop the remembered scroll position first.
                _chat_frame(page).evaluate(
                    "() => { localStorage.removeItem('transcript-scroll:' + %r); location.reload(); }"
                    % FIXTURE_AGENT_ID
                )
                expect(_chat(page).locator(".message-list").first).to_be_visible(timeout=15000)
            chat = _chat(page)
            frame = _chat_frame(page)
            frame.wait_for_function(
                "() => { const el = document.querySelector('.transcript-scroll'); "
                "return el && el.scrollHeight > el.clientHeight * 2 "
                "&& el.scrollHeight - el.scrollTop - el.clientHeight <= 1; }",
                timeout=30000,
            )
            chat.locator(".transcript-scroll").hover()
            before = frame.evaluate(_MESSAGE_OFFSETS_JS)
            for tick in range(30):
                page.mouse.wheel(0, -wheel_px)
                # The tick reaches the page only once its main thread is free, and measuring the rest of the history
                # can hold that thread for a few hundred ms on a slow machine, so wait for the motion to land.
                frame.wait_for_function(_WHEEL_TICK_LANDED_JS, arg=[before, wheel_px / 2], timeout=5000)
                after = frame.evaluate(_MESSAGE_OFFSETS_JS)
                shared = sorted(after[key] - before[key] for key in set(before) & set(after))
                assert shared, (
                    f"attempt {attempt}, tick {tick}: the view jumped to unrelated messages "
                    f"({sorted(before)[:3]} -> {sorted(after)[:3]})"
                )
                median_motion_px = shared[len(shared) // 2]
                assert abs(median_motion_px - wheel_px) < wheel_px / 2, (
                    f"attempt {attempt}, tick {tick}: one {wheel_px}px wheel tick moved the messages {median_motion_px}px"
                )
                before = after


# watching


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_page_watches_its_chat_only_while_shown_and_focused(e2e_server: RunningWorkspace, page: Page) -> None:
    """The watchers route lists the chat's page while its window shows it and its document has focus, and drops it
    when the focus moves to the chat list beside it or the window is minimized."""
    _open_fixture_chat(page, e2e_server)
    watchers_url = f"{e2e_server.chat_url}/api/chats/{FIXTURE_AGENT_ID}/watchers"

    def wait_for_watcher_count(count: int, described: str) -> None:
        wait_for(
            lambda: len(get_json(watchers_url)["watched_by"]) == count,
            timeout=15.0,
            poll_interval=0.1,
            error_message=f"the watchers route never showed {described}",
        )

    composer = _chat(page).locator(".message-input-textbox")
    composer.click()
    wait_for_watcher_count(1, "the focused chat page watching")

    # A press on the chat list takes the focus into the root's own document, out of the chat page.
    _chat_root(page).locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]').click()
    wait_for_watcher_count(0, "the blurred chat page stop watching")

    composer.click()
    wait_for_watcher_count(1, "the refocused chat page watching again")

    # A click on the focused window's taskbar entry minimizes it: the page is hidden in place.
    entry = _taskbar_entry(page, _the_chat_window(e2e_server)["id"])
    entry.click()
    expect(entry).to_have_attribute("data-minimized", "true")
    wait_for_watcher_count(0, "the hidden chat page stop watching")


# desktops


@pytest.mark.timeout(120, func_only=False)
def test_switching_desktops_preserves_chat_transcript(tmp_path: Path, page: Page) -> None:
    """A chat window shown again by a desktop switch still shows its own transcript.

    Windows belong to a desktop: opening the chat on a second desktop (through the agent's open
    op) is a window of its own there, and switching back shows the first desktop's window, whose
    page was held hidden.
    """
    with _running_e2e_server(tmp_path) as server:
        _open_fixture_chat(page, server)
        expect(_chat(page).locator(".message-user", has_text="Hello agent!").first).to_be_visible(timeout=15000)
        home_window = _the_chat_window(server)["id"]

        page.locator('[data-tray-widget="overview"]').click()
        expect(page.locator("[data-overview]")).to_be_visible(timeout=5000)
        page.locator("[data-overview-new-desktop]").click()
        wait_for(lambda: len(_desktops(server)) == 2, timeout=10.0, poll_interval=0.1)
        (created,) = [desktop["id"] for desktop in _desktops(server) if desktop["id"] != _HOME_DESKTOP_ID]
        expect(page.locator(f'[data-desktop-id="{created}"]')).to_be_visible(timeout=15000)
        expect(_taskbar_entry(page, home_window)).to_have_count(0)

        client_id = _client_id(page)
        _wait_for_client_on_desktop(server, client_id, created)
        _open_fixture_chat_by_op(server, client_id)
        wait_for(lambda: len(_chat_windows(server, created)) == 1, timeout=15.0, poll_interval=0.1)
        expect(page.locator("iframe[data-live-page]:visible")).to_have_count(1, timeout=15000)
        expect(_chat(page).locator(".message-user", has_text="Hello agent!").first).to_be_visible(timeout=15000)
        assert [window["id"] for window in _chat_windows(server)] == [home_window]

        page.locator('[data-tray-widget="overview"]').click()
        expect(page.locator("[data-overview]")).to_be_visible(timeout=5000)
        page.locator(f'[data-overview-desktop="{_HOME_DESKTOP_ID}"]').click()
        expect(_taskbar_entry(page, home_window)).to_be_visible(timeout=15000)
        expect(_chat(page).locator(".message-user", has_text="Hello agent!").first).to_be_visible(timeout=15000)
        expect(_chat(page).locator(".message-list-empty")).to_have_count(0)
        expect(_chat(page).locator(".message-list-not-found")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_a_draft_intake_navigated_into_the_shown_chat_lands_in_its_composer_and_the_root_reports_the_selection_alone(
    tmp_path: Path, page: Page
) -> None:
    """A ``current_chat`` draft intake (the desktop's "Design your own..."), pointed at the window showing the chat:
    the chat app holds the draft and answers the chat's path with the token; navigated there, the root applies it
    into that chat's composer, unsent, and the window's stored path goes back to the selection alone, so a reload
    of the window drafts nothing again (post-launch-paths plan section 4.3)."""
    with _running_e2e_server(tmp_path) as server:
        _open_fixture_chat(page, server)
        expect(_chat(page).locator(".message-input-textbox")).to_be_visible(timeout=15000)
        assert _the_chat_window(server)["path"] == _FIXTURE_ROOT_PATH
        client_id = _client_id(page)
        _wait_for_client_on_desktop(server, client_id, _HOME_DESKTOP_ID)

        draft = "Draw me a seal"
        path = _post_intake(
            server,
            {"message": draft, "target": "current_chat", "is_draft": "true", "window_path": _FIXTURE_ROOT_PATH},
        )
        assert path.startswith(f"{_FIXTURE_ROOT_PATH}&intake=")
        _navigate_chat_window(server, client_id, path)
        expect(_chat(page).locator(".message-input-textbox")).to_have_value(draft, timeout=15000)
        _wait_for_chat_window_path(server, lambda path: path == _FIXTURE_ROOT_PATH, "the selection alone")
        assert _chat(page).locator(".message-user", has_text=draft).count() == 0
        # The token was consumed: the same path applies nothing a second time.
        _navigate_chat_window(server, client_id, path)
        _wait_for_chat_window_path(server, lambda path: path == _FIXTURE_ROOT_PATH, "the selection alone")
        expect(_chat(page).locator(".message-input-textbox")).to_have_value(draft)


# Flaky: the second navigate to the same /send path is sometimes dropped by the shell. The page's report of
# leaving it (after Escape) and the navigate back can land in one reconcile, where the shell's stale-snapshot
# guard (livePages.ts follow(), pendingReport.fromPath) takes the deliberate navigate for a stale snapshot.
@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_a_chat_selector_intake_offers_the_picker_and_sends_the_text_to_the_chat_picked(
    tmp_path: Path, page: Page
) -> None:
    """A ``chat_selector`` intake (the desktop's Ctrl+Enter row) with two chats to choose from: the chat app holds
    the choice and answers the picker's path; navigated there, the root opens the picker over the chats; Escape
    drops the intake and the text with it, and picking a chat applies the intake there, which sends the text through
    the ordinary send path and selects the chat. Either way the window's stored path goes back to the selection
    alone, so a reload of the window offers nothing again (post-launch-paths plan section 3.6)."""
    with _running_e2e_server(tmp_path, additional_agents=[(_SECOND_AGENT_ID, "Second chat")]) as server:
        _open_fixture_chat(page, server)
        expect(_chat(page).locator(".message-input-textbox")).to_be_visible(timeout=15000)
        client_id = _client_id(page)
        _wait_for_client_on_desktop(server, client_id, _HOME_DESKTOP_ID)
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        root = _chat_root(page)
        text = "Carry on with the seal"

        def _navigate_to_pick() -> None:
            path = _post_intake(server, {"message": text, "target": "chat_selector"})
            assert path.startswith("/?intake=")
            _navigate_chat_window(server, client_id, path)
            expect(root.locator("[data-send-picker]")).to_be_visible(timeout=15000)
            expect(root.locator(".send-picker-text")).to_contain_text(text)

        _navigate_to_pick()
        root.locator("[data-send-picker-search]").press("Escape")
        expect(root.locator("[data-send-picker]")).to_have_count(0)
        _wait_for_chat_window_path(server, lambda path: path == _FIXTURE_ROOT_PATH, "the selection alone")
        assert messenger.sent == []

        _navigate_to_pick()
        root.locator(f'[data-send-target="{FIXTURE_AGENT_ID}"]').click()
        expect(root.locator("[data-send-picker]")).to_have_count(0)
        wait_for(lambda: (FIXTURE_AGENT_ID, text) in messenger.sent, timeout=10.0)
        _wait_for_chat_window_path(server, lambda path: path == _FIXTURE_ROOT_PATH, "the selection alone")
        # The recording messenger writes nothing into the fixture transcript, so the bubble is not looked for.


@pytest.mark.timeout(120, func_only=False)
def test_a_chat_selector_intake_with_one_chat_sends_to_it_on_the_server_and_the_page_shows_the_chat(
    tmp_path: Path, page: Page
) -> None:
    """A ``chat_selector`` intake on a workspace with one chat is finished by the chat app itself: the text goes to
    that chat through the ordinary send path and the answer is the chat's path alone, so the window lands on the
    chat with nothing left for the root to apply and no picker."""
    with _running_e2e_server(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        text = "Carry on with the seal"
        path = _post_intake(server, {"message": text, "target": "chat_selector"})
        assert path == _FIXTURE_ROOT_PATH
        wait_for(lambda: (FIXTURE_AGENT_ID, text) in messenger.sent, timeout=15.0)
        page.goto(f"{server.chat_url}{path}")
        expect(page.locator("iframe.chat-root-frame")).to_have_count(1, timeout=15000)
        assert page.locator("[data-send-picker]").count() == 0


# starting a chat


@pytest.mark.timeout(120, func_only=False)
def test_the_chat_list_opened_with_nothing_selected_shows_the_most_recent_chat(tmp_path: Path, page: Page) -> None:
    """The chat list is never open empty: at ``/`` it selects the most recent chat and reports that selection."""
    with _running_e2e_server(tmp_path) as server:
        _land(page, server, "?" + urllib.parse.urlencode({"open": f"{CHAT_APP_NAME}:/"}))
        expect(page.locator("iframe[data-live-page]")).to_have_count(1, timeout=15000)
        _wait_for_chat_window_path(server, lambda path: path == _FIXTURE_ROOT_PATH, "the most recent chat's selection")
        expect(_chat_root(page).locator("iframe.chat-root-frame:visible")).to_have_count(1, timeout=15000)
        expect(_chat_root(page).locator(".chat-root-empty")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_the_chat_list_leads_with_the_main_chat_and_lands_on_the_next_main_chat_when_it_goes(
    tmp_path: Path, page: Page
) -> None:
    """The seeded welcome chat is the main chat: it heads the list, set apart from the rest and marked, ahead of
    a chat messaged since, and it is the chat the list shows with nothing selected. When it goes, the chat messaged
    most recently becomes the main chat at once, takes its place at the head, and is the chat the list lands on.

    The root is opened at the chat app's own URL, with no shell client connected: seeding also owes the welcome chat
    an auto-opened window, which would move a shell's chat window onto it whatever the root itself selected."""
    with _running_e2e_server(tmp_path) as server:
        agent_manager = server.chat_state.agent_manager
        agent_manager.record_message_sent(ChatId(FIXTURE_AGENT_ID))
        welcome = agent_manager.seed_chat(
            "Welcome",
            (SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready! How would you like to start?"),),
        )
        page.goto(f"{server.chat_url}/")
        expect(page).to_have_url(f"{server.chat_url}{chat_root_path(welcome.chat_id)}", timeout=15000)
        rows = page.locator(".chat-rail-row")
        expect(rows).to_have_count(2, timeout=15000)
        expect(rows.nth(0)).to_have_attribute("data-chat-id", welcome.chat_id)
        expect(rows.nth(0)).to_have_attribute("data-main", "true")
        expect(rows.nth(1)).to_have_attribute("data-chat-id", FIXTURE_AGENT_ID)
        main_group = page.locator(".chat-rail-main-group .chat-rail-row")
        expect(main_group).to_have_count(1)

        assert agent_manager.discard_provisional_chat(welcome.chat_id)

        expect(page).to_have_url(f"{server.chat_url}{_FIXTURE_ROOT_PATH}", timeout=15000)
        expect(rows).to_have_count(1)
        expect(rows.nth(0)).to_have_attribute("data-chat-id", FIXTURE_AGENT_ID)
        expect(rows.nth(0)).to_have_attribute("data-main", "true")


def test_making_a_chat_the_main_chat_from_its_menu_moves_it_to_the_head_of_the_list(
    tmp_path: Path, page: Page
) -> None:
    """A chat's right-click menu stars it as the main chat: it takes the welcome chat's place at the head of the list,
    marked, and the welcome chat drops back among the rest."""
    with _running_e2e_server(tmp_path) as server:
        agent_manager = server.chat_state.agent_manager
        welcome = agent_manager.seed_chat(
            "Welcome",
            (SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready! How would you like to start?"),),
        )
        page.goto(f"{server.chat_url}/")
        rows = page.locator(".chat-rail-row")
        expect(rows).to_have_count(2, timeout=15000)
        expect(rows.nth(0)).to_have_attribute("data-chat-id", welcome.chat_id)

        page.locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]').click(button="right")
        page.locator('.chat-rail-menu [data-menu-row="make-main"]').click()

        expect(rows.nth(0)).to_have_attribute("data-chat-id", FIXTURE_AGENT_ID)
        expect(rows.nth(0)).to_have_attribute("data-main", "true")
        expect(page.locator(".chat-rail-row[data-main]")).to_have_count(1)
        assert agent_manager.get_main_chat_id() == ChatId(FIXTURE_AGENT_ID)


@pytest.mark.timeout(120, func_only=False)
def test_a_new_chat_with_nothing_signed_in_offers_the_provider_chooser_over_the_chat_list(
    tmp_path: Path, page: Page
) -> None:
    """With no account the chat app mints a chat that waits for its first send, and the chat list showing it opens the
    provider chooser over everything it frames, so the chooser outlives a change of the chat on screen; no agent is
    created until an account is chosen (post-launch-paths plan section 4.6)."""
    with _running_e2e_server(tmp_path, is_account_signed_in=False) as server:
        chat_frame = _start_new_chat(page, server)
        expect(_chat_root(page).locator('[data-e2e="provider-chooser"]')).to_be_visible(timeout=15000)
        # Under the chooser, the composer's provider row already says there is no provider to start on.
        expect(chat_frame.locator(".model-selector-not-connected")).to_have_text("Add a provider", timeout=15000)
        # Neither the shell nor the chat's page draws a chooser of its own: the chat list's is the one that opens.
        assert page.locator('[data-e2e="provider-chooser"]').count() == 0
        assert chat_frame.locator('[data-e2e="provider-chooser"]').count() == 0
        assert [str(chat.chat_id) for chat in server.chat_state.agent_manager.get_chat_snapshots()] == [
            FIXTURE_AGENT_ID
        ]
        awaiting = server.chat_state.agent_manager.get_provisional_chats()
        assert [chat.phase.value for chat in awaiting] == ["awaiting_first_send"]
        # The root reports the awaiting chat's selection alone, so the window keeps it on reload.
        _wait_for_chat_window_path(
            server, lambda path: path == chat_root_path(awaiting[0].chat_id), "the awaiting chat's selection"
        )
        page.reload()
        expect(page.locator("iframe[data-live-page]")).to_have_count(1, timeout=15000)
        expect(_chat_root(page).locator(".chat-root")).to_be_visible(timeout=15000)
        expect(_chat_root(page).locator('[data-e2e="provider-chooser"]')).to_be_visible(timeout=15000)


@pytest.mark.timeout(120, func_only=False)
def test_the_new_chat_button_starts_on_a_signed_in_account_once_the_most_recent_one_is_removed(
    tmp_path: Path, page: Page
) -> None:
    """An account removed after the chat list read the account list is never the one New chat starts on: the chat
    starts on the account still signed in, with no refusal shown."""
    with _switched_workspace(tmp_path, additional_accounts=(("anthropic", "Anthropic"),)) as server:
        kept, removed = server.account_ids
        _open_fixture_chat(page, server)
        delete_account(removed)
        manager = server.chat_state.agent_manager

        with page.expect_response(lambda response: response.url.endswith("/api/chats/create")) as created:
            _chat_root(page).locator(".chat-rail-new").first.click()

        assert created.value.status == 201
        chat_id = created.value.json()["chat_id"]

        def account_of_new_chat() -> str | None:
            provisional = manager.get_provisional_chat(chat_id)
            if provisional is not None:
                return provisional.account_id
            listed = [chat for chat in manager.get_chat_snapshots() if str(chat.chat_id) == chat_id]
            return listed[0].active_agent.account_id if listed else None

        wait_for(lambda: account_of_new_chat() is not None, timeout=15.0)
        assert account_of_new_chat() == kept
        expect(_chat_root(page).locator(".modal-card")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_a_chat_shows_its_account_was_removed_elsewhere_without_a_send(tmp_path: Path, page: Page) -> None:
    """Removing a chat's account outside its page (another chat, another window) is pushed to the page, which shows
    the signed-out notice in place of the composer straight away, before anything is typed."""
    with _running_e2e_server(tmp_path) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_editable(timeout=15000)
        expect(chat.locator(".message-input-signed-out")).to_have_count(0)

        delete_account(server.account_ids[0])
        server.chat_state.agent_manager._accounts_index_poller.poll_once()

        expect(chat.locator(".message-input-signed-out")).to_contain_text(
            "You signed out of the account this chat runs on.", timeout=15000
        )
        expect(chat.locator(".message-input-textbox")).to_be_disabled()


# What Imbue Studio tells the shell it frames, as the desktop app does: here, that it opens the bug report. A shell
# with no frame around it is its own embedder, so the word is posted to its own window; ``canPopOut`` is the one field
# the contract requires.
_STUDIO_OPENS_HELP_SCRIPT: Final[str] = (
    '() => window.postMessage({ type: "minds:embedder-capabilities", canPopOut: false, opensHelp: true }, "*")'
)


@pytest.mark.timeout(60, func_only=False)
def test_a_send_no_agent_could_be_asked_about_offers_a_bug_report_through_the_shell(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """Chat is a built-in app, so where an ask would meet what failed (here the chat app cannot read its agent list,
    which an ask goes through too) the composer's notice offers Report a bug in its place, once Imbue Studio has said
    it opens one."""
    page.route(
        f"**/api/chats/{FIXTURE_AGENT_ID}/message",
        lambda route: route.fulfill(
            status=503,
            content_type="application/json",
            body=json.dumps(
                {
                    "detail": "mngr observe is down",
                    "user_facing_message": "Chat couldn't load this workspace's chats.",
                    "kind": "agent_list_unreadable",
                }
            ),
        ),
    )
    _open_fixture_chat(page, e2e_server)
    page.evaluate(_STUDIO_OPENS_HELP_SCRIPT)
    chat = _chat(page)
    expect(chat.locator(".message-input-textbox")).to_be_editable(timeout=15000)

    chat.locator(".message-input-textbox").fill("hello")
    chat.locator(".message-input-textbox").press("Enter")

    notice = chat.locator(".composer-notice")
    expect(notice).to_contain_text("Chat couldn't load this workspace's chats.", timeout=15000)
    expect(notice.get_by_role("button", name="Report a bug")).to_be_visible(timeout=15000)
    expect(notice.get_by_role("button", name="Ask an agent to fix this")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_a_send_refused_for_a_removed_account_offers_a_provider_instead_of_retry(tmp_path: Path, page: Page) -> None:
    """A message sent into a chat whose account was removed after the page read the account list is refused, and
    the notice leads to the provider chooser rather than a Retry that would be refused the same way; the message
    stays in the composer."""
    with _running_e2e_server(tmp_path) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_editable(timeout=15000)
        delete_account(server.account_ids[0])

        chat.locator(".message-input-textbox").fill("are you still there?")
        chat.locator(".message-input-textbox").press("Enter")

        notice = chat.locator(".composer-notice")
        expect(notice).to_contain_text("You signed out of the account this chat runs on.", timeout=15000)
        expect(chat.locator(".modal-card")).to_have_count(0)
        expect(notice.get_by_role("button", name="Try again")).to_have_count(0)
        expect(notice.get_by_role("button", name="Restart")).to_have_count(0)
        notice.get_by_role("button", name="Choose a provider").click()
        expect(chat.locator('[data-e2e="provider-chooser"]')).to_be_visible(timeout=15000)
        expect(chat.locator(".message-input-textbox")).to_have_value("are you still there?")


def _allow_mngr_config_in_pytest(tmp_path: Path) -> None:
    """Opt the workspace's mngr project config into pytest, for a real messenger, which loads it on every send.

    mngr refuses, under pytest, any config file that does not opt in, and the workspace's local layer is the create
    defaults the chat app wrote as the account was signed in.
    """
    local_settings = tmp_path / "project-config" / "settings.local.toml"
    local_settings.write_text("is_allowed_in_pytest = true\n" + local_settings.read_text())


def _append_user_turn(session_file: Path, uuid: str, text: str) -> None:
    """Write a user turn holding ``text`` to the fixture agent's transcript, as Claude records one it took."""
    with open(session_file, "a") as handle:
        handle.write(json.dumps(user_record(uuid, datetime.now(UTC).isoformat(), text)) + "\n")


@pytest.mark.timeout(120, func_only=False)
def test_a_send_mngr_could_not_confirm_is_sent_again_and_says_so_under_the_message(tmp_path: Path, page: Page) -> None:
    """mngr could not confirm the first send, so the chat app sent the message again, which landed: no notice, the
    composer empties, and the message's bubble carries a collapsed "Sent again" line whose help says what happened.
    When the first copy turns out to have arrived too, its second copy folds into that line rather than showing as a
    second bubble."""
    text = "did you get this?"
    sent: list[str] = []
    messenger = scripted_send_mngr_messenger([SendFailureKind.SUBMISSION_UNCONFIRMED], sent)
    with running_workspace(tmp_path, messenger=messenger) as server:
        _allow_mngr_config_in_pytest(tmp_path)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_editable(timeout=15000)

        chat.locator(".message-input-textbox").fill(text)
        chat.locator(".message-input-textbox").press("Enter")
        wait_for(lambda: len(sent) == 2, timeout=15.0, error_message="the unconfirmed send was never sent again")
        expect(chat.locator(".message-input-textbox")).to_have_value("")
        expect(chat.locator(".composer-notice")).to_have_count(0)

        _append_user_turn(server.session_file, "resent-u-first", text)
        bubble = chat.locator(".message-user", has_text=text)
        expect(bubble).to_have_count(1, timeout=15000)
        note = bubble.locator(".message-resent-note")
        expect(note).to_contain_text("Sent again")
        expect(note.locator(".message-resent-note-text")).to_have_count(0)
        note.get_by_role("button", name="What does sent again mean?").click()
        expect(note.locator(".message-resent-note-text")).to_have_text(
            "Imbue Studio couldn't confirm the agent received this message, so it sent it again. "
            "If the first copy arrived too, the agent may see it twice."
        )

        _append_user_turn(server.session_file, "resent-u-second", text)
        # A reply after the second copy, so the page has drawn that copy once the reply shows.
        with open(server.session_file, "a") as handle:
            handle.write(
                json.dumps(
                    {
                        "type": "assistant",
                        "uuid": "resent-a-after-second",
                        "timestamp": datetime.now(UTC).isoformat(),
                        "message": {
                            "role": "assistant",
                            "model": "claude-opus-4-6",
                            "content": [{"type": "text", "text": "Got it, twice."}],
                            "stop_reason": "end_turn",
                            "usage": {"input_tokens": 5, "output_tokens": 4},
                        },
                    }
                )
                + "\n"
            )
        expect(chat.get_by_text("Got it, twice.")).to_be_visible(timeout=15000)
        expect(chat.locator(".message-user-bubble", has_text=text)).to_have_count(1)
        expect(chat.locator(".message-resent-note")).to_have_count(1)
        assert sent == [text, text]

        # The chat app keeps the send, so the page says the same after a reload.
        _open_fixture_chat(page, server)
        reloaded = _chat(page)
        expect(reloaded.get_by_text("Got it, twice.")).to_be_visible(timeout=15000)
        expect(reloaded.locator(".message-user-bubble", has_text=text)).to_have_count(1)
        expect(reloaded.locator(".message-resent-note")).to_have_count(1)


_PASTE_JS = """(textbox, text) => {
    const data = new DataTransfer();
    data.setData("text/plain", text);
    textbox.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
}"""

# Long enough to become an attachment, its last line one a truncated copy would lose.
_LONG_PASTE = "".join(f"line {index} of the pasted report\n" for index in range(1, 500)) + "LAST-LINE-OF-THE-PASTE"


def _paste(textbox: Locator, text: str) -> None:
    textbox.evaluate(_PASTE_JS, text)


@pytest.mark.timeout(120, func_only=False)
def test_a_long_paste_is_sent_as_an_attachment_the_agent_reads_whole(tmp_path: Path, page: Page) -> None:
    """A long paste becomes a chip saying how many lines it holds, the typed words stay in the box, and the agent is
    sent those words with a line naming the uploaded file, which holds the whole paste and lives in the chat's own
    folder."""
    sent: list[str] = []
    messenger = scripted_send_mngr_messenger([], sent)
    with running_workspace(tmp_path, messenger=messenger) as server:
        _allow_mngr_config_in_pytest(tmp_path)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        textbox = chat.locator(".message-input-textbox")
        expect(textbox).to_be_editable(timeout=15000)

        textbox.fill("Summarize this:")
        _paste(textbox, _LONG_PASTE)
        chip = chat.locator(".composer-attachment--ready")
        expect(chip).to_contain_text("pasted-text-1.txt", timeout=15000)
        expect(chip).to_contain_text("Pasted text, 500 lines")
        expect(textbox).to_have_value("Summarize this:")

        textbox.press("Enter")
        wait_for(lambda: len(sent) == 1, timeout=15.0, error_message="the message with the paste was never sent")
        match = re.fullmatch(r"Summarize this:\n\nSee attachment here: \[pasted-text-1\.txt\]\((\S+)\)", sent[0])
        assert match is not None, sent[0]
        stored = Path(match.group(1))
        assert stored.name == "pasted-text-1.txt"
        assert stored.parent.parent == (tmp_path / "chats" / FIXTURE_AGENT_ID / "uploads").absolute()
        assert stored.read_text() == _LONG_PASTE
        expect(chat.locator(".composer-attachment")).to_have_count(0)
        link = chat.locator(".message-user", has_text="Summarize this:").get_by_role("link", name="pasted-text-1.txt")
        expect(link).to_be_visible(timeout=15000)


@pytest.mark.timeout(120, func_only=False)
def test_a_long_paste_goes_back_into_the_box_as_text(tmp_path: Path, page: Page) -> None:
    """The chip's "Paste as text" puts the whole paste back where the caret is and deletes its uploaded copy."""
    with running_workspace(tmp_path) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        textbox = chat.locator(".message-input-textbox")
        expect(textbox).to_be_editable(timeout=15000)

        textbox.fill("Before: ")
        _paste(textbox, _LONG_PASTE)
        chip = chat.locator(".composer-attachment--ready")
        expect(chip).to_contain_text("pasted-text-1.txt", timeout=15000)
        chip.hover()
        chip.get_by_role("button", name="Paste as text").click()
        expect(chat.locator(".composer-attachment")).to_have_count(0)
        expect(textbox).to_have_value(f"Before: {_LONG_PASTE}")
        wait_for(
            lambda: not list((tmp_path / "chats").rglob("pasted-text-1.txt")),
            timeout=15.0,
            error_message="the pasted text's uploaded copy was left behind",
        )


@pytest.mark.timeout(120, func_only=False)
def test_a_send_still_unconfirmed_when_sent_again_asks_the_user_to_check_before_sending_it_once_more(
    tmp_path: Path, page: Page
) -> None:
    """The chat app's own second send could not be confirmed either, so it sends nothing more itself: the notice says
    so in its own words, with mngr's diagnostics behind See details, offers neither Retry nor Restart, and the message
    stays in the composer and is sent again only when Send again is pressed."""
    text = "did you get this?"
    sent: list[str] = []
    messenger = scripted_send_mngr_messenger(
        [SendFailureKind.SUBMISSION_UNCONFIRMED, SendFailureKind.SUBMISSION_UNCONFIRMED],
        sent,
        failure_reason=f"Timeout waiting for message submission evidence: no evidence probe confirmed the submission "
        f"within 30s\npane content:\n❯ {text}",
    )
    with running_workspace(tmp_path, messenger=messenger) as server:
        _allow_mngr_config_in_pytest(tmp_path)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_editable(timeout=15000)

        chat.locator(".message-input-textbox").fill(text)
        chat.locator(".message-input-textbox").press("Enter")

        notice = chat.locator(".composer-notice")
        expect(notice).to_contain_text(
            "Your message may not have arrived, and the agent may already have it. Check its terminal before you "
            "send it again.",
            timeout=15000,
        )
        # A closed <details> is not rendered, so the notice's inner text is what the user sees before opening it.
        expect(notice).not_to_contain_text("Timeout waiting", use_inner_text=True)
        expect(notice.locator(".see-details-text")).to_contain_text("Timeout waiting")
        expect(notice.get_by_role("button", name="Try again")).to_have_count(0)
        expect(notice.get_by_role("button", name="Restart")).to_have_count(0)
        expect(chat.locator(".message-input-textbox")).to_have_value(text)
        assert sent == [text, text]

        notice.get_by_role("button", name="Send again").click()
        wait_for(lambda: len(sent) == 3, timeout=15.0, error_message="Send again never sent the message")
        expect(chat.locator(".composer-notice")).to_have_count(0, timeout=15000)
        assert sent == [text, text, text]


@pytest.mark.timeout(120, func_only=False)
def test_an_unconfirmed_message_whose_turn_lands_leaves_the_composer_and_closes_its_notice(
    tmp_path: Path, page: Page
) -> None:
    """A send still unconfirmed after the chat app sent it again goes back in the composer with its notice, and when
    the agent's turn for it reaches the transcript after all, the copy comes out of the composer and the notice
    closes, so nothing is left to send a third time."""
    text = "did you get this?"
    sent: list[str] = []
    messenger = scripted_send_mngr_messenger(
        [SendFailureKind.SUBMISSION_UNCONFIRMED, SendFailureKind.SUBMISSION_UNCONFIRMED], sent
    )
    with running_workspace(tmp_path, messenger=messenger) as server:
        _allow_mngr_config_in_pytest(tmp_path)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_editable(timeout=15000)
        chat.locator(".message-input-textbox").fill(text)
        chat.locator(".message-input-textbox").press("Enter")
        notice = chat.locator(".composer-notice")
        expect(notice).to_contain_text("Your message may not have arrived", timeout=15000)
        expect(chat.locator(".message-input-textbox")).to_have_value(text)

        _append_user_turn(server.session_file, "unconfirmed-u-landed", text)

        expect(chat.locator(".composer-notice")).to_have_count(0, timeout=15000)
        expect(chat.locator(".message-input-textbox")).to_have_value("")
        assert sent == [text, text]


@pytest.mark.timeout(120, func_only=False)
def test_a_chat_awaiting_its_first_send_with_nothing_signed_in_offers_a_provider_in_place_of_the_composer(
    tmp_path: Path, page: Page
) -> None:
    """A message typed before a provider is connected could not be sent, so with the chooser dismissed the composer
    stays in view but disabled, under a sentence and a button that opens the same chooser again, over the chat list
    that opened it."""
    with _running_e2e_server(tmp_path, is_account_signed_in=False) as server:
        chat_frame = _start_new_chat(page, server)
        chooser = _chat_root(page).locator('[data-e2e="provider-chooser"]')
        expect(chooser).to_be_visible(timeout=15000)
        chooser.locator('[aria-label="Close"]').click()
        expect(chooser).to_have_count(0, timeout=15000)
        expect(chat_frame.locator(".message-input-no-provider")).to_contain_text(
            "Connect an AI provider to start chatting.", timeout=15000
        )
        expect(chat_frame.locator(".message-input-textbox")).to_be_disabled()
        chat_frame.locator(".message-input-choose-provider").click()
        expect(chooser).to_be_visible(timeout=15000)
        assert chat_frame.locator('[data-e2e="provider-chooser"]').count() == 0


@pytest.mark.timeout(120, func_only=False)
def test_the_provider_chooser_stays_up_when_the_seeded_welcome_chat_arrives_over_an_awaiting_chat(
    tmp_path: Path, page: Page
) -> None:
    """The welcome chat can arrive after the chat list has opened a chat awaiting its first
    send, and its window moves the list onto it. The chooser the list opened is the same one throughout, so a
    sign-in the user has started is neither lost nor redrawn, and the welcome chat's page opens no second one."""
    with _running_e2e_server(tmp_path, is_account_signed_in=False) as server:
        awaiting_frame = _start_new_chat(page, server)
        chooser = _chat_root(page).locator('[data-e2e="provider-chooser"]')
        expect(chooser).to_be_visible(timeout=15000)
        expect(awaiting_frame.locator(".message-input-no-provider")).to_be_visible(timeout=15000)
        drawn = chooser.element_handle()

        welcome = server.chat_state.agent_manager.seed_chat(
            "Welcome",
            (SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready! How would you like to start?"),),
        )
        # What the Imbue Studio app sends once its seed answers, as the shell's relay hands it to this app.
        _post_chat_json(
            server,
            "/api/focus-chat",
            {"type": "minds:focus-chat", "client_id": _client_id(page), "chatId": welcome.chat_id},
        )

        _wait_for_chat_window_path(
            server, lambda path: path == chat_root_path(welcome.chat_id), "the welcome chat's selection"
        )
        welcome_frame = _chat(page, welcome.chat_id)
        expect(welcome_frame.locator(".message-input-no-provider")).to_be_visible(timeout=15000)
        expect(chooser).to_be_visible()
        assert drawn.evaluate("element => element.isConnected") is True
        assert welcome_frame.locator('[data-e2e="provider-chooser"]').count() == 0


# Installed in every frame before its scripts run: the shell's document (the top frame here, with no Imbue Studio chrome
# above it) records each ``minds:provider-chooser-on-screen`` a frame of it posts, into ``window.__chooserReports``.
_RECORD_CHOOSER_REPORTS_SCRIPT = """
(() => {
  if (window !== window.top) return;
  window.__chooserReports = [];
  window.addEventListener("message", (event) => {
    if (event.data?.type === "minds:provider-chooser-on-screen") window.__chooserReports.push(event.data);
  });
})();
"""

_WELCOME_TURNS = (SeedTurn(role=SeedRole.ASSISTANT, text="Your workspace is ready! How would you like to start?"),)


def _seed_welcome_chat(page: Page, server: RunningWorkspace) -> str:
    """Open a welcome chat on its turns and show it; its id."""
    seeded = server.chat_state.agent_manager.seed_chat(MAIN_CHAT_NAME, _WELCOME_TURNS)
    _post_chat_json(
        server,
        "/api/focus-chat",
        {"type": "minds:focus-chat", "client_id": _client_id(page), "chatId": seeded.chat_id},
    )
    return str(seeded.chat_id)


def _enter_new_workspace(page: Page, server: RunningWorkspace) -> Locator:
    """Land on a brand-new workspace's shell and ask for the chat list as the Imbue Studio app does on entry (a
    ``minds:focus-chat`` with no chat, as the shell's relay hands it to the chat app); the chat list's chooser."""
    page.add_init_script(_RECORD_CHOOSER_REPORTS_SCRIPT)
    _land(page, server)
    _post_chat_json(server, "/api/focus-chat", {"type": "minds:focus-chat", "client_id": _client_id(page)})
    return _chat_root(page).locator('[data-e2e="provider-chooser"]')


@pytest.mark.timeout(120, func_only=False)
def test_a_new_workspace_with_nothing_signed_in_shows_the_provider_chooser_before_any_chat_exists(
    tmp_path: Path, page: Page
) -> None:
    """Entering a brand-new workspace, the chat list comes up from its pinned window with the provider chooser over it
    before the welcome chat is seeded and before the first agent listing, and tells the chrome once that the chooser
    is on screen. The listing finding no chats starts no empty chat beside the welcome chat to come; the welcome chat
    lands under the same chooser, whose page opens no second one."""
    with running_workspace(
        tmp_path,
        is_account_signed_in=False,
        is_first_listing_running=True,
        is_chat_pinned=True,
    ) as server:
        chooser = _enter_new_workspace(page, server)
        expect(chooser).to_be_visible(timeout=15000)
        expect(chooser).not_to_contain_text("Loading providers", timeout=15000)
        page.wait_for_function("() => window.__chooserReports.length === 1", timeout=15000)
        assert page.evaluate("() => window.__chooserReports") == [{"type": "minds:provider-chooser-on-screen"}]
        (window,) = _chat_windows(server)
        assert window["path"] == "/"
        manager = server.chat_state.agent_manager
        assert not manager.is_agent_list_known()
        expect(_chat_root(page).locator(".chat-root-empty")).to_contain_text(
            "Connect an AI provider to start chatting."
        )
        drawn = chooser.element_handle()

        manager._adopt_initial_listing([])
        expect(_chat_root(page).locator(".chat-root-empty")).to_be_visible()
        page.wait_for_timeout(1000)
        assert manager.get_provisional_chats() == []
        expect(_chat_root(page).locator(".chat-rail-row")).to_have_count(0)

        welcome_id = _seed_welcome_chat(page, server)
        expect(_chat_root(page).locator(f'iframe.chat-root-frame[data-chat-id="{welcome_id}"]')).to_be_visible(
            timeout=15000
        )
        welcome_frame = _chat(page, welcome_id)
        expect(welcome_frame.locator(".message-input-no-provider")).to_be_visible(timeout=15000)
        expect(_chat_root(page).locator(".chat-rail-row")).to_have_count(1)
        expect(chooser).to_be_visible()
        assert drawn.evaluate("element => element.isConnected") is True
        assert welcome_frame.locator('[data-e2e="provider-chooser"]').count() == 0
        assert page.evaluate("() => window.__chooserReports.length") == 1


@pytest.mark.timeout(120, func_only=False)
def test_the_provider_chooser_shown_at_entry_closes_reopens_from_the_empty_list_and_stays_closed_for_the_welcome_chat(
    tmp_path: Path, page: Page
) -> None:
    """The chooser a new workspace opens before any chat exists can be closed: the empty list then says a provider
    comes first, with a button that opens it again. Closed when the welcome chat arrives, it stays closed, and the
    welcome chat's own notice offers it."""
    with running_workspace(
        tmp_path,
        is_account_signed_in=False,
        is_first_listing_running=True,
        is_chat_pinned=True,
    ) as server:
        chooser = _enter_new_workspace(page, server)
        expect(chooser).to_be_visible(timeout=15000)
        chooser.locator('[aria-label="Close"]').click()
        expect(chooser).to_have_count(0, timeout=15000)
        empty = _chat_root(page).locator(".chat-root-empty")
        expect(empty).to_contain_text("Connect an AI provider to start chatting.")
        empty.locator(".chat-root-choose-provider").click()
        expect(chooser).to_be_visible(timeout=15000)
        chooser.locator('[aria-label="Close"]').click()
        expect(chooser).to_have_count(0, timeout=15000)

        server.chat_state.agent_manager._adopt_initial_listing([])
        welcome_frame = _chat(page, _seed_welcome_chat(page, server))
        expect(welcome_frame.locator(".message-input-no-provider")).to_be_visible(timeout=15000)
        page.wait_for_timeout(1000)
        expect(chooser).to_have_count(0)
        welcome_frame.locator(".message-input-choose-provider").click()
        expect(chooser).to_be_visible(timeout=15000)


@pytest.mark.timeout(120, func_only=False)
def test_a_first_message_sent_with_nothing_signed_in_waits_in_the_chat_composer(tmp_path: Path, page: Page) -> None:
    """A message sent from the launcher with nothing signed in raises no dialog: it waits in the new chat's disabled
    composer while the chat asks for a provider, ready to send once one is signed in."""
    dialogs: list[str] = []

    def record_and_dismiss(dialog: Dialog) -> None:
        dialogs.append(dialog.message)
        dialog.dismiss()

    page.on("dialog", record_and_dismiss)
    with _running_e2e_server(tmp_path, is_account_signed_in=False) as server:
        _land(page, server)
        page.locator("[data-launcher-field] textarea").fill("Plan my week")
        menu = page.locator("[data-launcher-overlay]")
        expect(menu).to_be_visible(timeout=10000)
        menu.locator(f'[data-launch="{CHAT_APP_NAME}:new"]').click()
        expect(page.locator("iframe[data-live-page]")).to_have_count(1, timeout=15000)
        chat_frame = _chat(page, None)
        expect(_chat_root(page).locator('[data-e2e="provider-chooser"]')).to_be_visible(timeout=15000)
        expect(chat_frame.locator(".message-input-textbox")).to_have_value("Plan my week", timeout=15000)
        expect(chat_frame.locator(".message-input-textbox")).to_be_disabled()
        assert dialogs == []


# Installed in every frame before its scripts run: records each placeholder screen or text the chat page ever
# draws, however briefly, into ``window.__placeholdersSeen``.
_RECORD_PLACEHOLDERS_SEEN_SCRIPT = """
(() => {
  const texts = ["This chat is no longer here", "This chat has nothing to show yet", "Loading terminal output",
    "Starting the chat", "Loading events", "No events yet", "Send a message to start this chat"];
  const seen = new Set();
  window.__placeholdersSeen = [];
  const check = () => {
    const root = document.documentElement;
    if (!root) return;
    if (document.querySelector(".message-list-not-found") && !seen.has("not-found")) seen.add("not-found");
    const body = root.innerText || "";
    for (const text of texts) if (body.includes(text)) seen.add(text);
    window.__placeholdersSeen = [...seen];
  };
  new MutationObserver(check).observe(document, { childList: true, subtree: true, characterData: true });
})();
"""


@pytest.mark.timeout(120, func_only=False)
def test_a_new_chat_with_an_account_is_a_blank_ready_chat_from_the_start(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With an account signed in a new chat is created at once on it, and the page is an empty chat with its composer
    ready from the first frame: it says the chat is starting while the agent is created, and that it is ready once it
    lands, and never shows a placeholder screen -- not even for a single frame, which is how a flash of a "not found" or
    "loading" screen shows up."""
    release_create = tmp_path / "release-create"
    monkeypatch.setenv("FAKE_MNGR_CREATE_RELEASE_FILE", str(release_create))
    page.add_init_script(_RECORD_PLACEHOLDERS_SEEN_SCRIPT)
    with _running_e2e_server(tmp_path) as server:
        try:
            chat = _start_new_chat(page, server)
            # The long wait only covers the chat page's socket, which in CI has taken about twenty seconds to
            # connect and bring the provisional record; the create itself is held until released below.
            expect(chat.locator(".message-list-creating")).to_have_count(1, timeout=45000)
            expect(chat.locator(".message-input-textbox")).to_be_editable()
            expect(chat.locator(".message-list-creating")).to_have_text("Starting your chat…")
            # The provider row is there before the agent is: it names the account the chat starts on.
            expect(chat.locator(".model-selector-provisional")).to_have_text("Anthropic")
            composer_while_starting = chat.locator(".message-input-textbox").bounding_box()
            assert chat.locator('[data-e2e="provider-chooser"]').count() == 0
        finally:
            release_create.touch()

        expect(chat.locator(".message-list-empty")).to_have_count(1, timeout=15000)
        expect(chat.locator(".message-list-empty")).to_have_text("Your chat is ready.")
        expect(chat.locator(".message-input-textbox")).to_be_editable()
        # The agent's own menu takes the row over without moving the composer above it.
        expect(chat.locator(".model-selector-trigger")).to_be_visible()
        assert chat.locator(".message-input-textbox").bounding_box() == composer_while_starting
        seen = [text for frame in page.frames for text in frame.evaluate("window.__placeholdersSeen || []")]
        assert seen == [], "a new chat showed placeholder screens while it started: {}".format(seen)


@pytest.mark.timeout(120, func_only=False)
def test_a_message_sent_while_a_new_chat_starts_stays_where_it_is_and_is_the_chats_first(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A message typed while the chat is being created sits where the transcript will put it, and
    stays there when the chat lands; it reaches the new agent as its first message, with nothing
    sent ahead of it."""
    release_create = tmp_path / "release-create"
    monkeypatch.setenv("FAKE_MNGR_CREATE_RELEASE_FILE", str(release_create))
    messenger = RecordingMngrMessenger()
    with running_workspace(tmp_path, messenger=messenger) as server:
        try:
            chat = _start_new_chat(page, server)
            # The create is held until released below, so the long wait only covers the chat page's socket,
            # which in CI has taken about twenty seconds to connect and bring the provisional record.
            expect(chat.locator(".message-list-creating")).to_have_count(1, timeout=45000)
            chat.locator(".message-input-textbox").fill("hello")
            chat.locator(".message-input-textbox").press("Enter")
            bubble = chat.locator(".outgoing-message")
            expect(bubble).to_be_visible(timeout=5000)
            assert messenger.sent == [], "the create is still running, so nothing can have been delivered"
            box_while_starting = bubble.bounding_box()
            assert box_while_starting is not None
        finally:
            release_create.touch()

        wait_for(lambda: len(messenger.sent) > 0, timeout=30.0, error_message="the message never reached the agent")
        expect(chat.locator(".message-list-creating")).to_have_count(0, timeout=15000)

        assert [message for _agent_id, message in messenger.sent] == ["hello"]
        box_once_landed = bubble.bounding_box()
        assert box_once_landed is not None
        assert box_once_landed["y"] == box_while_starting["y"]


@pytest.mark.timeout(120, func_only=False)
def test_a_message_held_for_a_new_chat_deleted_elsewhere_comes_back_to_the_composer(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A message the chat app holds for a chat still being created goes back into the box, with the not-delivered
    notice, when the chat is deleted from somewhere else before its agent lands: the chat app drops what it held."""
    release_create = tmp_path / "release-create"
    monkeypatch.setenv("FAKE_MNGR_CREATE_RELEASE_FILE", str(release_create))
    messenger = RecordingMngrMessenger()
    with running_workspace(tmp_path, messenger=messenger) as server:
        try:
            chat = _start_new_chat(page, server)
            expect(chat.locator(".message-list-creating")).to_have_count(1, timeout=45000)
            chat.locator(".message-input-textbox").fill("hello")
            chat.locator(".message-input-textbox").press("Enter")
            expect(chat.locator(".outgoing-message")).to_be_visible(timeout=5000)
            agent_manager = server.chat_state.agent_manager
            (provisional,) = agent_manager.get_provisional_chats()
            wait_for(
                lambda: [held.text for held in agent_manager.get_provisional_chats()[0].held_sends] == ["hello"],
                timeout=10.0,
                error_message="the chat app never held the message",
            )
            _post_chat_json(server, f"/api/chats/{provisional.chat_id}/destroy", {})
        finally:
            release_create.touch()

        notice = chat.locator(".composer-notice")
        expect(notice).to_contain_text("Your message wasn't delivered.", timeout=15000)
        expect(chat.locator(".message-input-textbox")).to_have_value("hello")
        expect(chat.locator(".outgoing-message")).to_have_count(0)
        assert messenger.sent == []


@pytest.mark.timeout(120, func_only=False)
def test_a_message_sent_from_the_launcher_as_the_first_run_provider_page_is_left_is_sent_to_the_main_chat(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new workspace's owner presses Next on the provider page, which starts the main chat's agent, and sends a
    message with the launcher's Enter before that agent is up: the message shows in the main chat as a sent one,
    the composer stays empty, and the agent takes it as it lands, with the welcome ahead of it."""
    release_create = tmp_path / "release-create"
    monkeypatch.setenv("FAKE_MNGR_CREATE_RELEASE_FILE", str(release_create))
    messenger = RecordingMngrMessenger()
    with running_workspace(tmp_path, messenger=messenger, is_chat_pinned=True) as server:
        main_chat_id = server.chat_state.agent_manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True).chat_id
        try:
            _land(page, server)
            # Entering the workspace, the Imbue Studio app asks for the chat list, whose page tells the shell the
            # provider page is owed.
            _post_chat_json(server, "/api/focus-chat", {"type": "minds:focus-chat", "client_id": _client_id(page)})
            page.frame_locator("#first-run-cover").locator("#first-run-next").click(timeout=30000)
            expect(page.locator("#first-run-cover")).to_have_count(0, timeout=15000)

            launcher_field = page.locator("[data-launcher-field] textarea")
            launcher_field.fill("Write hello.py")
            main_chat_row = page.locator(f'[data-launcher-overlay] [data-launch="{CHAT_APP_NAME}:main"]')
            expect(main_chat_row).to_have_attribute("data-highlighted", "true", timeout=10000)
            launcher_field.press("Enter")

            chat = _chat(page, main_chat_id)
            # The long wait covers the chat page's socket connecting and bringing the provisional record; the
            # create itself is held until released below.
            expect(chat.locator(".held-send", has_text="Write hello.py")).to_be_visible(timeout=45000)
            expect(chat.locator(".message-input-textbox")).to_have_value("")
            assert messenger.sent == [], "the create is still running, so nothing can have been delivered"
        finally:
            release_create.touch()

        wait_for(lambda: len(messenger.sent) > 0, timeout=30.0, error_message="the message never reached the agent")
        ((_agent_id, delivered),) = messenger.sent
        assert FIRST_RUN_WELCOME[0].text in delivered
        assert delivered.endswith("\nWrite hello.py")
        expect(chat.locator(".message-input-textbox")).to_have_value("")


# Installed before the provider page's scripts run: records how Next's slot looks at the moment the first connected
# account's row lands in the document, into ``window.__nextSlotAsRowLanded``.
_RECORD_NEXT_SLOT_AS_ROW_LANDS_SCRIPT = """
(() => {
  const observer = new MutationObserver(() => {
    if (document.querySelector("[data-first-run-account]") === null) return;
    const slot = getComputedStyle(document.querySelector("[data-first-run-next-slot]"));
    window.__nextSlotAsRowLanded = { visibility: slot.visibility, opacity: slot.opacity };
    observer.disconnect();
  });
  observer.observe(document, { childList: true, subtree: true });
})();
"""


def _open_first_run_provider_page(page: Page, server: RunningWorkspace) -> None:
    """Open the provider page at the chat app's own URL, the page the shell's cover frames."""
    page.goto(f"{server.chat_url}/?view=first-run")
    expect(page.locator("#first-run-providers")).to_be_visible(timeout=15000)


def _connect_account(server: RunningWorkspace, lane: str, display: str) -> str:
    """Sign an account in as a finished sign-in does, wherever it ran, and announce it to the pages; its id."""
    account_id, _ = mint_account_dir()
    commit_account(account_id, lane, display)
    server.chat_state.agent_manager._accounts_index_poller.poll_once()
    return account_id


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_provider_page_lists_a_connected_account_on_one_row_and_brings_next_in_after_it(
    tmp_path: Path, page: Page
) -> None:
    """With nothing connected the page offers Skip and holds Next hidden in its place. A connection lands as a row
    marked Connected on a narrower card, ahead of Add another: Skip goes, and Next, still hidden as the row lands,
    comes in a beat later."""
    page.add_init_script(_RECORD_NEXT_SLOT_AS_ROW_LANDS_SCRIPT)
    with _running_e2e_server(tmp_path, is_account_signed_in=False) as server:
        _open_first_run_provider_page(page, server)
        expect(page.locator('[data-first-run-lane="anthropic"]')).to_be_visible(timeout=15000)
        next_button = page.locator("#first-run-next")
        expect(page.locator("#first-run-skip")).to_be_visible()
        expect(next_button).to_be_hidden()
        expect(next_button).to_be_disabled()
        card = page.locator("[data-first-run-card]")
        card_before = _box(card)

        account_id = _connect_account(server, "anthropic", "Anthropic")

        row = page.locator(f'[data-first-run-account="{account_id}"]')
        expect(row.locator("[data-first-run-connected]")).to_have_text("Connected", timeout=15000)
        expect(page.locator("[data-first-run-lane]")).to_have_count(0)
        expect(page.locator("#first-run-skip")).to_have_count(0)
        expect(page.locator("[data-first-run-add-another]")).to_be_visible()
        assert page.evaluate("() => window.__nextSlotAsRowLanded") == {"visibility": "hidden", "opacity": "0"}
        expect(next_button).to_be_visible()
        expect(next_button).to_be_enabled()
        card_after = _box(card)
        assert card_after["right"] - card_after["left"] == 520 < card_before["right"] - card_before["left"]


@pytest.mark.timeout(120, func_only=False)
def test_under_reduced_motion_next_comes_in_with_the_first_connected_account(tmp_path: Path, page: Page) -> None:
    """With reduced motion asked for, Next neither waits nor fades: it is there whole as the first account's row
    lands."""
    page.emulate_media(reduced_motion="reduce")
    page.add_init_script(_RECORD_NEXT_SLOT_AS_ROW_LANDS_SCRIPT)
    with _running_e2e_server(tmp_path, is_account_signed_in=False) as server:
        _open_first_run_provider_page(page, server)
        expect(page.locator('[data-first-run-lane="anthropic"]')).to_be_visible(timeout=15000)
        expect(page.locator("#first-run-next")).to_be_hidden()

        account_id = _connect_account(server, "anthropic", "Anthropic")

        expect(page.locator(f'[data-first-run-account="{account_id}"]')).to_be_visible(timeout=15000)
        assert page.evaluate("() => window.__nextSlotAsRowLanded") == {"visibility": "visible", "opacity": "1"}


@pytest.mark.timeout(120, func_only=False)
def test_make_default_on_the_first_run_provider_page_pins_that_account_and_moves_the_tag(
    tmp_path: Path, page: Page
) -> None:
    """With two accounts connected one row is tagged Default and the other offers Make default; pressing it pins
    that account as the workspace's default, and the tag moves to it."""
    with running_workspace(tmp_path, additional_accounts=(("openai", "OpenAI"),)) as server:
        _open_first_run_provider_page(page, server)
        expect(page.locator("[data-first-run-account]")).to_have_count(2, timeout=15000)
        tagged = page.locator("[data-first-run-account]:has([data-first-run-default])")
        expect(tagged).to_have_count(1)
        was_default = tagged.get_attribute("data-first-run-account")
        (made_default,) = [account_id for account_id in server.account_ids if account_id != was_default]

        page.locator(f'[data-first-run-account="{made_default}"] [data-first-run-make-default]').click()

        expect(page.locator(f'[data-first-run-account="{made_default}"] [data-first-run-default]')).to_have_text(
            "Default", timeout=15000
        )
        expect(page.locator(f'[data-first-run-account="{was_default}"] [data-first-run-make-default]')).to_be_visible()
        assert read_index().default_account == made_default


_CONNECTED_ROW_COLUMNS = (
    "[data-first-run-connected]",
    "[data-first-run-default], [data-first-run-make-default]",
    "[data-first-run-remove]",
)


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_provider_page_lines_up_the_columns_of_its_connected_rows_and_fits_them_on_a_phone(
    tmp_path: Path, page: Page
) -> None:
    """With two accounts connected one row ends in the short Default tag and the other in Make default, and still
    each row's Connected, default control and Remove start on the same edge as the other row's. On a phone's width
    every row still fits, its provider's name clear of its status."""
    page.set_viewport_size({"width": 1100, "height": 760})
    with running_workspace(tmp_path, additional_accounts=(("openai", "OpenAI"),)) as server:
        _open_first_run_provider_page(page, server)
        rows = page.locator("[data-first-run-account]")
        expect(rows).to_have_count(2, timeout=15000)
        expect(page.locator("[data-first-run-make-default]")).to_have_count(1)

        for column in _CONNECTED_ROW_COLUMNS:
            lefts = {_box(row.locator(column))["left"] for row in rows.all()}
            assert len(lefts) == 1, f"{column} starts at {sorted(lefts)} across the rows"

        page.set_viewport_size({"width": 375, "height": 760})

        for name in ("Anthropic", "OpenAI"):
            provider = page.get_by_text(name, exact=True)
            row = rows.filter(has=provider)
            assert _box(provider)["right"] <= _box(row.locator("[data-first-run-connected]"))["left"]
            assert row.evaluate("(row) => row.scrollWidth <= row.clientWidth")


@pytest.mark.timeout(120, func_only=False)
def test_add_another_on_the_first_run_provider_page_explains_itself_on_hover_and_opens_the_chooser_on_its_lanes(
    tmp_path: Path, page: Page
) -> None:
    """The connected list ends in an Add another row whose hover shows a word on using several providers; pressing
    it opens the chooser, titled Add another AI, on every lane."""
    with _running_e2e_server(tmp_path) as server:
        _open_first_run_provider_page(page, server)
        add_another = page.locator("[data-first-run-add-another]")
        expect(add_another).to_contain_text("Seamlessly switch providers and plans", timeout=15000)
        tip = page.get_by_role("tooltip")
        expect(tip).to_be_hidden()

        add_another.hover()

        expect(tip).to_be_visible()
        expect(tip).to_contain_text("Studio supports multiple subscriptions")
        add_another.click()
        chooser = page.locator('[data-e2e="provider-chooser"]')
        expect(chooser).to_contain_text("Add another AI", timeout=15000)
        for lane_id in ("anthropic", "openai", "google"):
            expect(chooser.locator(f'[data-e2e="lane-{lane_id}"]')).to_be_visible()


_HOW_THE_LANES_FIT_THE_SCROLL_BOX_SCRIPT = """
(dialog) => {
  const lanes = [...dialog.querySelectorAll('[data-e2e^="lane-"]')];
  const body = lanes[0].closest('.overflow-y-auto');
  const box = body.getBoundingClientRect();
  return {
    count: lanes.length,
    scrolls: body.scrollHeight > body.clientHeight,
    blank_below: Math.round(box.bottom - Math.max(...lanes.map((lane) => lane.getBoundingClientRect().bottom))),
    outside: lanes
      .filter((lane) => lane.getBoundingClientRect().bottom > box.bottom || lane.getBoundingClientRect().top < box.top)
      .map((lane) => lane.dataset.e2e),
  };
}
"""


@pytest.mark.timeout(120, func_only=False)
def test_add_another_ai_shows_every_lane_on_a_short_laptop_window_and_a_tile_starts_its_sign_in(
    tmp_path: Path, page: Page
) -> None:
    """Add another AI lays its lanes out as the page's tiles, so on a short laptop window every lane, the last
    (API key) included, is in view as the dialog opens, with nothing to scroll, and on a tall one the dialog ends
    under its tiles; a tile drills into its sign-in."""
    page.set_viewport_size({"width": 1280, "height": 640})
    with _running_e2e_server(tmp_path) as server:
        _open_first_run_provider_page(page, server)
        page.locator("[data-first-run-add-another]").click()
        chooser = page.locator('[data-e2e="provider-chooser"]')
        expect(chooser).to_contain_text("Add another AI", timeout=15000)
        api_key = chooser.locator('[data-e2e="lane-api-key"]')
        expect(api_key).to_be_visible()

        fit = chooser.evaluate(_HOW_THE_LANES_FIT_THE_SCROLL_BOX_SCRIPT)
        assert fit["count"] == len(LANES)
        assert (fit["scrolls"], fit["outside"]) == (False, [])

        page.set_viewport_size({"width": 1440, "height": 900})

        # Only the body's own bottom padding (12px) is left under the last row of tiles.
        assert chooser.evaluate(_HOW_THE_LANES_FIT_THE_SCROLL_BOX_SCRIPT)["blank_below"] <= 12

        api_key.click()

        expect(chooser.get_by_role("button", name="Back")).to_be_visible()
        expect(chooser.locator('[data-e2e^="lane-"]')).to_have_count(0)


# Flaky: in CI the chat page's socket has twice taken about twenty seconds to connect while the create failed at
# once, so the notice arrived after a twenty-second wait had given up; the wait below outlasts that stall.
@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_a_create_that_fails_keeps_the_window_with_the_reason_and_a_retry(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed ``mngr create`` is the in-page failure state in the chat's own window, with what mngr printed behind
    See details and a "Try again" on the same account, not a window that vanishes; the retry lands the chat under
    the same id once mngr cooperates."""
    monkeypatch.setenv("FAKE_MNGR_CREATE_EXIT_CODE", "3")
    with _running_e2e_server(tmp_path) as server:
        chat = _start_new_chat(page, server)
        failed = chat.locator(".message-list-create-failed")
        expect(failed.locator(".failure-state-message")).to_have_text(
            "This chat's agent couldn't be started. If it fails again, start a new chat on a different provider.",
            timeout=45000,
        )
        expect(failed.locator(".see-details-text")).to_contain_text("exited with code 3")
        expect(failed.locator(".see-details-text")).to_contain_text("create failed on purpose")
        expect(failed.get_by_role("button", name="Try again")).to_be_visible()
        # The composer stays under the notice: a message held through the failure is back in it.
        expect(chat.locator(".message-input-textbox")).to_be_visible()
        # The instance stays listed, in the error state, so the window survives a reload.
        _wait_for_chat_window_path(
            server,
            lambda path: path.startswith("/?chat=") and path != _FIXTURE_ROOT_PATH,
            "a path selecting the new chat",
        )
        page.reload()
        chat = _shown_chat(page)
        expect(chat.locator(".message-list-create-failed")).to_be_visible(timeout=15000)
        # The retry runs the create again on the same account (the fake mngr reads its exit
        # status per run), and the composer replaces the notice when the agent registers.
        monkeypatch.delenv("FAKE_MNGR_CREATE_EXIT_CODE")
        chat.locator(".message-list-create-failed").get_by_role("button", name="Try again").click()
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=20000)
        expect(chat.locator(".message-list-create-failed")).to_have_count(0, timeout=15000)


# switching a chat to another harness (the handoff, spec section 5)


def _open_provider_menu(chat: FrameLocator) -> None:
    """Open the composer's model card and its provider menu."""
    chat.locator(".model-selector-trigger").click()
    chat.locator('[data-menu-row="providers"]').click()
    expect(chat.locator('[data-menu-part="submenu"]')).to_be_visible()


def _choose_pending_account(chat: FrameLocator, provider: str, label: str) -> None:
    """Press an account in the provider menu and arm the switch from the dialog it opens.

    The row shows the provider and the harness as two spans, so it is found by the provider word;
    the strip above the composer then names the account by its composed label.
    """
    _open_provider_menu(chat)
    chat.locator('[data-menu-part="submenu"] button', has_text=provider).first.click()
    dialog = chat.locator(".modal-card")
    expect(dialog).to_contain_text("Switch to")
    dialog.get_by_role("button", name="Switch this chat").click()
    expect(chat.locator(".message-input-switch-strip")).to_contain_text(
        f"Your next message switches this chat to {label}"
    )


def _switch_and_send(chat: FrameLocator, message: str) -> None:
    """Type the message and press Switch and send; the choice was made in the dialog, so nothing asks again."""
    chat.locator(".message-input-textbox").fill(message)
    switch_button = chat.locator(".message-input-send-button--switch")
    expect(switch_button).to_contain_text("Switch and send")
    switch_button.click()


def _settled_chat_snapshot(server: RunningWorkspace) -> ChatSnapshot:
    """The chat's snapshot once its switch has left the record.

    The node turns "done" on the ``agent_switch`` marker, which the backend emits when it adopts
    the successor -- before it delivers the prompt and the held sends and clears the record -- so
    the page runs ahead of the record by those deliveries. Reading the snapshot the instant the
    page says done races them.
    """
    manager = server.chat_state.agent_manager

    def _settled() -> bool:
        snapshot = manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        return snapshot is not None and snapshot.handoff is None

    wait_for(_settled, timeout=30.0, poll_interval=0.1, error_message="the switch never left the chat's record")
    snapshot = manager.get_chat_snapshot(FIXTURE_AGENT_ID)
    assert snapshot is not None
    return snapshot


def _rebound_chat_snapshot(server: RunningWorkspace, account_id: str) -> ChatSnapshot:
    """The chat's snapshot once its rebind has landed: the same agent, now running on ``account_id``.

    A rebind leaves the record like any other switch, so the account has to be waited on too: the
    record clears the moment the agent is back, whichever account it came back on.
    """
    manager = server.chat_state.agent_manager

    def _rebound() -> bool:
        snapshot = manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        return snapshot is not None and snapshot.handoff is None and snapshot.active_agent.account_id == account_id

    wait_for(_rebound, timeout=30.0, poll_interval=0.1, error_message="the rebind never reached the chosen account")
    snapshot = manager.get_chat_snapshot(FIXTURE_AGENT_ID)
    assert snapshot is not None
    return snapshot


def _switched_workspace(
    tmp_path: Path,
    messenger: MngrMessenger | None = None,
    additional_accounts: tuple[tuple[str, str], ...] = (("openai", "OpenAI"),),
    session_events: Sequence[Mapping[str, Any]] | None = None,
) -> AbstractContextManager[RunningWorkspace]:
    return running_workspace(
        tmp_path,
        session_events=session_events,
        additional_accounts=additional_accounts,
        messenger=messenger,
    )


# A transcript with no user turn: the seeded welcome, as claude records a slash command, and the
# agent's greeting. A switch off it is a fresh start.
_WELCOME_ONLY_SESSION_EVENTS: list[dict[str, Any]] = [
    {
        "type": "user",
        "uuid": "uuid-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {
            "role": "user",
            "content": "<command-message>welcome</command-message>\n<command-name>/welcome</command-name>",
        },
    },
    {
        "type": "assistant",
        "uuid": "uuid-2",
        "timestamp": "2026-01-01T00:00:01Z",
        "message": {
            "role": "assistant",
            "model": "claude-opus-4-6",
            "content": [{"type": "text", "text": "Welcome! What shall we build?"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    },
]


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_with_no_user_turn_switches_at_once_and_leaves_no_handoff_node(tmp_path: Path, page: Page) -> None:
    """A fresh start through the browser: with only the welcome behind it, pressing another account asks nothing
    and switches at once. With nothing to hand off, the conversation shows no handoff node while the switch runs,
    only the line by the composer saying the new agent is starting, and once it has landed nothing stands between
    the two agents' turns."""
    with _switched_workspace(tmp_path, session_events=_WELCOME_ONLY_SESSION_EVENTS) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
        expect(chat.locator(".message-list")).to_contain_text("Welcome! What shall we build?")
        _open_provider_menu(chat)
        chat.locator('[data-menu-part="submenu"] button', has_text="OpenAI").first.click()

        # Nothing to hand over, so nothing asks and nothing is armed: the switch runs at once, one line in the
        # conversation says the chat is starting on Codex (no handoff, and nothing by the composer), and the chip
        # names Codex rather than the model it is leaving.
        expect(chat.locator('[data-handoff-status="active"]')).to_contain_text("Starting Codex")
        expect(chat.locator(".message-list")).not_to_contain_text("Handing off")
        expect(chat.locator(".agent-activity-indicator")).to_have_count(0)
        expect(chat.locator(".model-selector-trigger")).to_contain_text("Codex")
        expect(chat.locator(".modal-card")).to_have_count(0)
        expect(chat.locator(".message-input-switch-strip")).to_have_count(0)

        manager = server.chat_state.agent_manager

        def is_switched() -> bool:
            snapshot = manager.get_chat_snapshot(FIXTURE_AGENT_ID)
            return snapshot is not None and snapshot.handoff is None and snapshot.active_agent.harness.value == "codex"

        wait_for(is_switched, timeout=30.0)
        # No summary was asked of the retiring agent, and no node is left behind once the switch has
        # landed: the greeting still reads as Claude's reply, with the successor's segment straight after.
        messenger = manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        assert messenger.sent == []
        expect(chat.locator("[data-handoff-status]")).to_have_count(0, timeout=15000)
        expect(chat.locator(".message-list")).to_contain_text("Welcome! What shall we build?")
        snapshot = manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        assert snapshot is not None and len(snapshot.agent_ids) == 2
        chat.locator(".model-selector-trigger").click()
        expect(chat.locator('[data-menu-row="providers"]')).to_contain_text("OpenAI")


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_switches_to_another_harness_from_the_page(tmp_path: Path, page: Page) -> None:
    """The whole switch through the browser: the dialog, the armed strip, Switch and send, the held message,
    the handoff node's progress and completion, and the provider row on the new account."""
    with _switched_workspace(tmp_path, messenger=SummaryWritingMngrMessenger()) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
        # An ordinary send button until a lane is pending.
        chat.locator(".message-input-textbox").fill("draft")
        expect(chat.locator(".message-input-send-button--switch")).to_have_count(0)
        chat.locator(".message-input-textbox").fill("")

        _choose_pending_account(chat, "OpenAI", "OpenAI (Codex)")
        _switch_and_send(chat, "Carry on in Codex")

        # The typed message stays visible as a held bubble, and the handoff node in the conversation is the one
        # place that reports the switch's progress: nothing by the composer meanwhile.
        held = chat.locator(".held-send", has_text="Carry on in Codex")
        expect(held).to_be_visible(timeout=15000)
        expect(chat.locator('[data-handoff-status="active"]')).to_be_visible()
        expect(chat.locator(".agent-activity-indicator")).to_have_count(0)
        expect(chat.locator(".message-input-send-button--switch")).to_have_count(0)
        expect(chat.locator(".message-input-switch-strip")).to_have_count(0)

        # The switch completes against the fake mngr: the node closes live, and the chat is on Codex.
        expect(chat.locator('[data-handoff-status="done"]')).to_contain_text(
            "Handed off from Claude Code to Codex", timeout=30000
        )
        snapshot = _settled_chat_snapshot(server)
        # The typed message rode inside the successor's prompt, so the switch marker shows it as the
        # successor's opening bubble, and the held bubble that stood in for it is gone.
        opening = chat.locator('.message-list .message-user[id$=":message"]')
        expect(opening).to_have_count(1)
        expect(opening).to_contain_text("Carry on in Codex")
        expect(chat.locator(".outgoing-message")).to_have_count(0)
        assert snapshot.active_agent.harness.value == "codex"
        assert snapshot.active_agent.account_id == server.account_ids[1]
        assert len(snapshot.agent_ids) == 2
        # The provider row follows the new account, and the armed switch is spent.
        chat.locator(".model-selector-trigger").click()
        provider_row = chat.locator('[data-menu-row="providers"]')
        expect(provider_row).to_contain_text("OpenAI")
        expect(provider_row).not_to_contain_text("next message")


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_changes_account_in_place_from_the_page(tmp_path: Path, page: Page) -> None:
    """The rebind through the browser: a second account on the chat's own lane is a switch too, armed at once
    with no dialog; the strip's Change opens the dialog, where a model is picked for the agent; and the chat
    comes back on the same agent, on that model, with its transcript now read from the new account's folder."""
    with _switched_workspace(tmp_path, additional_accounts=(("anthropic", "Anthropic"),)) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
        expect(chat.locator(".message-list")).to_contain_text("Hello agent!")
        _open_provider_menu(chat)
        chat.locator('[data-menu-part="submenu"] button', has_text="Anthropic 2").first.click()
        # A rebind keeps the agent and its conversation, so nothing asks: the press arms the switch at
        # once. The strip's Change opens the dialog, whose picker starts from the model the agent keeps.
        expect(chat.locator(".message-input-switch-strip")).to_contain_text("Anthropic 2 (Claude Code)")
        expect(chat.locator(".modal-card")).to_have_count(0)
        chat.locator(".message-input-switch-change").click()
        dialog = chat.locator(".modal-card")
        expect(dialog).to_contain_text("Switch to Anthropic 2 (Claude Code)?")
        model = dialog.locator('.switch-dialog-model[data-dropdown-part="trigger"]')
        expect(model).to_have_text("Keep the current model")
        model.click()
        chat.locator('[data-dropdown-option="haiku"]').click()
        dialog.locator('.switch-dialog-effort[data-dropdown-part="trigger"]').click()
        chat.locator('[data-dropdown-option="high"]').click()
        dialog.get_by_role("button", name="Switch this chat").click()
        expect(chat.locator(".message-input-switch-strip")).to_contain_text(
            "Your next message switches this chat to Anthropic 2 (Claude Code), Haiku 5.5 · High"
        )

        chat.locator(".message-input-textbox").fill("Carry on on the other account")
        switch_button = chat.locator(".message-input-send-button--switch")
        expect(switch_button).to_contain_text("Switch and send")
        switch_button.click()

        # The rebind runs against the fake mngr and lands the same agent on the second account.
        second_account = server.account_ids[1]
        snapshot = _rebound_chat_snapshot(server, second_account)
        assert snapshot.agent_ids == (FIXTURE_AGENT_ID,)
        # The session file followed the agent into the new account's folder, and the confirming
        # message went through the ordinary send path once the agent was back.
        assert list((account_dir(second_account) / "projects").rglob(f"{FIXTURE_SESSION_ID}.jsonl"))
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        wait_for(lambda: (FIXTURE_AGENT_ID, "Carry on on the other account") in messenger.sent, timeout=10.0)
        # The pick reached the agent through the model bar's own commands, then the note of the move, then the
        # message.
        assert [(agent, text.split("\n", 1)[0]) for agent, text in messenger.sent[-5:]] == [
            (FIXTURE_AGENT_ID, "/model haiku"),
            (FIXTURE_AGENT_ID, "/effort high"),
            (FIXTURE_AGENT_ID, "/fast off"),
            (FIXTURE_AGENT_ID, "<account-switch-note>"),
            (FIXTURE_AGENT_ID, "Carry on on the other account"),
        ]
        # The page keeps the transcript, no handoff node remains (the agent did not change), the held
        # bubble is gone, and the provider row names the new account with the choice spent.
        expect(chat.locator(".message-list")).to_contain_text("Hello agent!")
        expect(chat.locator(".held-send")).to_have_count(0, timeout=15000)
        expect(chat.locator("[data-handoff-status]")).to_have_count(0)
        expect(chat.locator(".message-input-cancel-switch-button")).to_have_count(0)
        chat.locator(".model-selector-trigger").click()
        provider_row = chat.locator('[data-menu-row="providers"]')
        expect(provider_row).to_contain_text("Anthropic 2")
        expect(provider_row).not_to_contain_text("next message")


# Records, on every change to a chat page, whether the message ``__watchedText`` names is on the page once it has been,
# and whether the status row is ever drawn above it: what the page showed in its place each time, if anything.
_RECORD_MESSAGE_GAPS_SCRIPT = """
(() => {
  window.__messageGaps = [];
  window.__rowsAbove = [];
  let isShown = false;
  const check = () => {
    const text = window.__watchedText;
    if (!text || !document.querySelector(".message-list-wrapper, .message-list-not-found")) return;
    const bubble = [...document.querySelectorAll(".outgoing-message, .held-send, .message-user")].find(
      (element) => (element.innerText || "").includes(text),
    );
    if (bubble === undefined) {
      if (isShown) window.__messageGaps.push((document.body.innerText || "").slice(0, 200));
      return;
    }
    isShown = true;
    const row = document.querySelector(".agent-activity-indicator");
    if (row !== null && (bubble.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_PRECEDING) !== 0) {
      window.__rowsAbove.push(row.innerText || "(dot)");
    }
  };
  new MutationObserver(check).observe(document, { childList: true, subtree: true, characterData: true });
})();
"""


@pytest.mark.timeout(120, func_only=False)
def test_a_message_sent_during_a_switch_stays_on_the_page_while_the_switch_delivers_it(
    tmp_path: Path, page: Page
) -> None:
    """A message sent while a chat switches is held, and the switch takes it off its held list as it delivers it,
    before its turn reaches the transcript; the chat's state is pushed meanwhile. The message stays on the page
    throughout, and the switch's status row stays below it."""
    confirming = "Carry on on the other account"
    follow_up = "Find what's using disk space here"
    page.add_init_script(f"window.__watchedText = {json.dumps(follow_up)};" + _RECORD_MESSAGE_GAPS_SCRIPT)
    is_delivering = {confirming: threading.Event(), follow_up: threading.Event()}
    is_released = {confirming: threading.Event(), follow_up: threading.Event()}
    messenger = HookedSendMngrMessenger()
    with _switched_workspace(
        tmp_path, messenger=messenger, additional_accounts=(("anthropic", "Anthropic"),)
    ) as server:
        manager = server.chat_state.agent_manager

        def hold_delivery(sent: str) -> None:
            if sent not in is_delivering:
                return
            is_delivering[sent].set()
            is_released[sent].wait(timeout=60.0)

        messenger.during_send.append(hold_delivery)
        try:
            _open_fixture_chat(page, server)
            chat = _chat(page)
            expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
            _open_provider_menu(chat)
            chat.locator('[data-menu-part="submenu"] button', has_text="Anthropic 2").first.click()
            expect(chat.locator(".message-input-switch-strip")).to_contain_text("Anthropic 2 (Claude Code)")
            _switch_and_send(chat, confirming)
            wait_for(is_delivering[confirming].is_set, timeout=30.0, error_message="the switch never delivered")

            # Sent from another window: every page shows a held send from the chat's snapshot.
            answer = _post_chat_json(
                server,
                f"/api/chats/{FIXTURE_AGENT_ID}/message",
                {"message": follow_up, "message_id": "follow-up-1"},
                expected_status=202,
            )
            assert answer["status"] == "held"
            # Holding a send pushes nothing of its own; with the delivery paused, the test stands in for the pushes
            # a running chat makes all the time.
            manager._broadcast_chats_updated()
            expect(chat.locator(".held-send", has_text=follow_up)).to_have_count(1, timeout=15000)
            is_released[confirming].set()

            wait_for(is_delivering[follow_up].is_set, timeout=30.0, error_message="the follow-up was never delivered")
            expect(chat.locator(".held-send", has_text=follow_up)).to_have_count(1, timeout=5000)
        finally:
            for event in is_released.values():
                event.set()
        frame = _chat_frame(page)
        assert frame.evaluate("window.__messageGaps") == []
        assert frame.evaluate("window.__rowsAbove") == []


# A turn that failed on the chat's own credential: Claude Code's stamped login notice.
_AUTH_FAILED_SESSION_EVENTS: list[dict[str, Any]] = [
    {
        "type": "user",
        "uuid": "uuid-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "message": {"role": "user", "content": "Hello agent!"},
    },
    {
        "type": "assistant",
        "uuid": "uuid-2",
        "timestamp": "2026-01-01T00:00:01Z",
        "isApiErrorMessage": True,
        "error": "authentication_failed",
        "message": {
            "role": "assistant",
            "model": "<synthetic>",
            "content": [{"type": "text", "text": "Login expired · Please run /login"}],
            "stop_reason": "stop_sequence",
            "usage": {},
        },
    },
]


def _sent_only_the_switch_note(messenger: RecordingMngrMessenger) -> bool:
    """Whether the fixture agent has been sent the note of its move and nothing else."""
    return [(agent, text.split("\n", 1)[0]) for agent, text in messenger.sent] == [
        (FIXTURE_AGENT_ID, f"<{ACCOUNT_SWITCH_NOTE_TAG}>")
    ]


def _backdate_sign_ins(server: RunningWorkspace) -> None:
    """Stamp every account as signed in before the fixture transcript's failed turn.

    The harness signs its accounts in as it starts, after the fixed timestamps the fixture
    transcript carries, which would read as a sign-in made since the turn failed."""
    for account_id in server.account_ids:
        (account_dir(account_id) / SIGNED_IN_AT_FILENAME).write_text("2000-01-01T00:00:00+00:00")


def _pick_from_auth_error_card(chat: FrameLocator, server: RunningWorkspace, account_id: str) -> None:
    """Follow "Switch to another provider" on the failed turn and pick ``account_id`` in the chooser.

    The chat's own account is listed as not working and cannot be picked.
    """
    expect(chat.locator(".message-list")).to_contain_text("Login expired", timeout=15000)
    chat.get_by_role("button", name="Switch to another provider").click()
    own = chat.locator(f'[data-e2e="pick-account-{server.account_ids[0]}"]')
    expect(own).to_be_disabled()
    expect(own.locator("xpath=..")).to_contain_text("Not working")
    chat.locator(f'[data-e2e="pick-account-{account_id}"]').click()


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_whose_turn_failed_on_its_login_hands_off_from_the_error_card(tmp_path: Path, page: Page) -> None:
    """Picking another harness's account from the auth-error card moves this chat there through the handoff,
    rather than opening a new chat, once its dialog is confirmed: nothing waits for the user's next send."""
    with _switched_workspace(
        tmp_path, messenger=SummaryWritingMngrMessenger(), session_events=_AUTH_FAILED_SESSION_EVENTS
    ) as server:
        _backdate_sign_ins(server)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        _pick_from_auth_error_card(chat, server, server.account_ids[1])

        dialog = chat.locator(".modal-card")
        expect(dialog).to_contain_text("Switch to Codex?")
        expect(dialog).to_contain_text(
            "Claude Code hands the conversation to OpenAI (Codex), which picks up where it stopped."
        )
        dialog.get_by_role("button", name="Switch this chat").click()

        expect(chat.locator('[data-handoff-status="done"]')).to_contain_text(
            "Handed off from Claude Code to Codex", timeout=30000
        )
        snapshot = _settled_chat_snapshot(server)
        assert snapshot.active_agent.account_id == server.account_ids[1]
        assert len(snapshot.agent_ids) == 2


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_whose_turn_failed_on_its_login_rebinds_from_the_error_card(tmp_path: Path, page: Page) -> None:
    """Picking another account on the chat's own harness and lane from the auth-error card rebinds this chat at
    once, with no dialog, and the agent is told of the move, which has it carry on with what the failure
    stopped."""
    messenger = RecordingMngrMessenger()
    with _switched_workspace(
        tmp_path,
        messenger=messenger,
        additional_accounts=(("anthropic", "Anthropic"),),
        session_events=_AUTH_FAILED_SESSION_EVENTS,
    ) as server:
        _backdate_sign_ins(server)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        _pick_from_auth_error_card(chat, server, server.account_ids[1])
        expect(chat.locator(".modal-card")).to_have_count(0)

        snapshot = _rebound_chat_snapshot(server, server.account_ids[1])
        assert snapshot.agent_ids == (FIXTURE_AGENT_ID,)
        wait_for(lambda: _sent_only_the_switch_note(messenger), timeout=15.0)
        expect(chat.locator(".message-input-switch-strip")).to_have_count(0)
        expect(chat.locator(".message-input-textbox")).to_have_value("")


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_whose_turn_failed_on_its_login_offers_the_message_again_once_signed_in(
    tmp_path: Path, page: Page
) -> None:
    """A sign-in of the chat's account finished anywhere reaches the open chat: the failed turn stops asking
    for a sign-in, and its message goes to the agent again on one press."""
    messenger = RecordingMngrMessenger()
    with _switched_workspace(tmp_path, messenger=messenger, session_events=_AUTH_FAILED_SESSION_EVENTS) as server:
        _backdate_sign_ins(server)
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.get_by_role("button", name="Sign in again")).to_be_visible(timeout=15000)

        # The sign-in finishing, as it does wherever it was started: the account's folder committed again.
        commit_account(server.account_ids[0], "anthropic", "Anthropic")
        server.chat_state.agent_manager._accounts_index_poller.poll_once()

        recovered = chat.locator(".message-list .message-auth-recovered")
        expect(recovered).to_contain_text("Signed in again.", timeout=15000)
        expect(chat.get_by_role("button", name="Sign in again")).to_have_count(0)
        recovered.get_by_role("button", name="Send your message again").click()
        wait_for(lambda: (FIXTURE_AGENT_ID, "Hello agent!") in messenger.sent, timeout=15.0)


def _usage_limit_session_events(resets_at: datetime) -> list[dict[str, Any]]:
    """A turn Claude Code refused for the account's spent plan, its record saying when the limit resets."""
    return [
        {
            "type": "user",
            "uuid": "uuid-1",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": "Hello agent!"},
        },
        {
            "type": "assistant",
            "uuid": "uuid-2",
            "timestamp": "2026-01-01T00:00:01Z",
            "isApiErrorMessage": True,
            "error": "rate_limit",
            "apiError": "usage_limit_reached",
            "apiErrorParams": {"rate_limit_info": {"resetsAt": int(resets_at.timestamp())}},
            "message": {
                "role": "assistant",
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "You've hit your 5-hour limit"}],
                "stop_reason": "stop_sequence",
                "usage": {},
            },
        },
    ]


@pytest.mark.timeout(90, func_only=False)
def test_a_chat_whose_plan_ran_out_arms_a_retry_from_the_card_and_calls_it_off(tmp_path: Path, page: Page) -> None:
    """ "Retry when the limit resets" has the chat app keep a retry of the refused message, which the card reports
    with the time it will be sent, until "Don't retry" calls it off."""
    resets_at = datetime.now(UTC) + timedelta(hours=1)
    with _switched_workspace(tmp_path, session_events=_usage_limit_session_events(resets_at)) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        card = chat.locator(".message-list .provider-error")
        expect(card).to_contain_text("usage limit reached", timeout=15000)

        card.get_by_role("button", name="Retry when the limit resets").click()
        expect(card).to_contain_text("Your message will be sent again when it resets ", timeout=15000)
        snapshot = server.chat_state.agent_manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        assert snapshot is not None and snapshot.active_agent.limit_retry is not None
        assert snapshot.active_agent.limit_retry.resets_at == resets_at.replace(microsecond=0)

        card.get_by_role("button", name="Don't retry").click()
        expect(card.get_by_role("button", name="Retry when the limit resets")).to_be_visible(timeout=15000)
        expect(card).to_contain_text("It resets ")
        snapshot = server.chat_state.agent_manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        assert snapshot is not None and snapshot.active_agent.limit_retry is None


@pytest.mark.timeout(90, func_only=False)
def test_a_switch_is_cancelled_while_the_summary_is_written_and_the_message_comes_back(
    tmp_path: Path, page: Page
) -> None:
    """Cancel during summarizing: the confirming message returns to the composer, the pending lane
    stays, and the chat is still its one agent."""
    with _switched_workspace(tmp_path) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
        _choose_pending_account(chat, "OpenAI", "OpenAI (Codex)")
        _switch_and_send(chat, "Carry on in Codex")

        # The recording messenger never writes the summary, so summarizing lasts the idle grace
        # period, long enough to call the switch off. The node reports the switch meanwhile.
        cancel = chat.locator(".message-input-cancel-switch-button")
        expect(cancel).to_be_visible(timeout=15000)
        expect(chat.locator('[data-handoff-status="active"]')).to_contain_text("Claude Code is writing a summary")
        cancel.click()

        expect(chat.locator(".message-input-textbox")).to_have_value("Carry on in Codex", timeout=15000)
        expect(chat.locator(".message-input-cancel-switch-button")).to_have_count(0)
        expect(chat.locator(".held-send")).to_have_count(0)
        # The armed switch survives the cancel, so the next send offers it again. The recording
        # messenger never lands the summary request in the fixture transcript, so no node is left
        # behind here (a real agent records the request, and the node then reads as called off:
        # ``handoff-node.test.ts``).
        expect(chat.locator(".message-input-send-button--switch")).to_contain_text("Switch and send")
        snapshot = server.chat_state.agent_manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        assert snapshot is not None and snapshot.handoff is None and len(snapshot.agent_ids) == 1
        expect(chat.locator("[data-handoff-status]")).to_have_count(0)


@pytest.mark.timeout(120, func_only=False)
def test_a_failed_switch_shows_its_reason_and_retries_on_a_third_account(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A create that fails leaves the failed page over the composer; a retry on another account completes."""
    with _switched_workspace(
        tmp_path,
        messenger=SummaryWritingMngrMessenger(),
        additional_accounts=(("openai", "OpenAI"), ("google", "Gemini")),
    ) as server:
        _open_fixture_chat(page, server)
        chat = _chat(page)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
        _choose_pending_account(chat, "OpenAI", "OpenAI (Codex)")
        # The fake mngr's create fails while this is set; the successor's create inherits it.
        monkeypatch.setenv("FAKE_MNGR_CREATE_EXIT_CODE", "3")
        _switch_and_send(chat, "Carry on in Codex")

        notice = chat.locator(".handoff-failed-notice")
        expect(notice).to_be_visible(timeout=30000)
        expect(notice.locator(".handoff-failed-title")).to_have_text("Couldn't start Codex")
        expect(notice.locator(".handoff-failed-reason")).to_have_count(0)
        expect(notice.locator(".see-details-text")).to_contain_text("mngr create exited with code 3")
        expect(chat.locator(".held-send", has_text="Carry on in Codex")).to_be_visible()
        snapshot = server.chat_state.agent_manager.get_chat_snapshot(FIXTURE_AGENT_ID)
        assert snapshot is not None and snapshot.handoff is not None
        assert snapshot.handoff.phase.value == "failed" and snapshot.status.value == "error"

        # Retry on the third account, with the create working again.
        monkeypatch.delenv("FAKE_MNGR_CREATE_EXIT_CODE")
        notice.locator('.handoff-retry-account[data-dropdown-part="trigger"]').click()
        chat.locator(f'[data-dropdown-option="{server.account_ids[2]}"]').click()
        notice.locator(".handoff-retry-button").click()

        expect(chat.locator('[data-handoff-status="done"]')).to_contain_text(
            "Handed off from Claude Code to Antigravity CLI", timeout=30000
        )
        expect(chat.locator(".handoff-failed-notice")).to_have_count(0)
        settled = _settled_chat_snapshot(server)
        assert settled.active_agent.harness.value == "antigravity"
        assert settled.active_agent.account_id == server.account_ids[2]
        # The lane picked before the failure is spent too: the next send is an ordinary one.
        chat.locator(".model-selector-trigger").click()
        provider_row = chat.locator('[data-menu-row="providers"]')
        expect(provider_row).to_contain_text("Gemini")
        expect(provider_row).not_to_contain_text("next:")


def _question_and_reply_events(uuid_prefix: str, question: str, reply: str) -> list[dict[str, Any]]:
    """A session of one user question and the assistant's finished reply to it."""
    return [
        user_record(f"{uuid_prefix}-1", "2026-01-01T00:00:00Z", question),
        assistant_record(f"{uuid_prefix}-2", "2026-01-01T00:00:01Z", [{"type": "text", "text": reply}], "end_turn"),
    ]


# A reply that links a file of the workspace and a service running in it (the workspace link routing plan), served
# with the real Files (its server over a folder of the test's own) and a stand-in for the app that opens URLs.
_LINKED_FILE_HREF = "/notes/plan%201.md"
_LINKED_SERVICE_URL = "http://localhost:3000/preview"
_OPEN_URL_HANDLER_PATH = "/api/open-url"
_LINKING_SESSION_EVENTS = _question_and_reply_events(
    "uuid-link",
    "Where are the plan and the preview?",
    f"The plan is [the plan file]({_LINKED_FILE_HREF}) and the preview is [the preview]({_LINKED_SERVICE_URL}).",
)


def _app_windows(server: RunningWorkspace, app: str) -> list[dict[str, Any]]:
    desktop = next(candidate for candidate in _desktops(server) if candidate["id"] == _HOME_DESKTOP_ID)
    return [window for window in desktop["windows"] if window["app"] == app]


def _open_fixture_chat_with_shell(page: Page, server: RunningWorkspace) -> None:
    """Open the fixture chat and wait until its page has the shell's handshake, before which a click on a link is the
    browser's rather than the workspace's. The page's first presence report goes out as that handshake arrives."""
    with page.expect_request(
        lambda request: request.method == "POST" and request.url.endswith(f"/api/chats/{FIXTURE_AGENT_ID}/presence"),
        timeout=15000,
    ):
        _open_fixture_chat(page, server)


def _bring_the_chat_over(page: Page, server: RunningWorkspace, client_id: str, covering_window_id: str) -> None:
    """Raise the chat window over the one that opened on top of it, as an agent's ``focus`` op does, so its links can
    be clicked again."""
    focus = {"op": "focus", "args": {"window": _the_chat_window(server)["id"], "client": client_id}}
    assert _post_op(server, {**focus, "requester": None}) == 200
    expect(page.locator(f'[data-window-id="{covering_window_id}"]')).to_have_attribute(
        "data-focused", "false", timeout=15000
    )


@pytest.mark.timeout(120, func_only=False)
def test_a_replys_file_link_opens_in_files_and_its_local_link_goes_to_the_app_that_opens_urls(
    tmp_path: Path, page: Page
) -> None:
    """Clicking a reply's file link opens the file on its view page in a Files window, and clicking it again
    (with a modifier) raises that window rather than opening another; a middle click on a local address sends it,
    with the client, to the app registered for ``open:url``. The chat never navigates and no browser window
    opens."""
    root = tmp_path / "viewer-root"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "plan 1.md").write_text("# The plan\n")
    opened_urls: list[dict[str, Any]] = []
    with (
        running_files(root) as files_url,
        serve_app(message_handling_app(opened_urls, _OPEN_URL_HANDLER_PATH, 200)) as url_opener,
    ):
        rows = (
            files_registry_row(files_url),
            registry_row_toml("browser", url_opener.http_url, message_handlers=[("open:url", _OPEN_URL_HANDLER_PATH)]),
        )
        with _running_e2e_server(tmp_path, session_events=_LINKING_SESSION_EVENTS, extra_rows=rows) as server:
            _open_fixture_chat_with_shell(page, server)
            chat = _chat(page)
            file_link = chat.get_by_role("link", name="the plan file")
            expect(file_link).to_be_visible(timeout=15000)
            chat_url = _chat_frame(page).url

            file_link.click()
            wait_for(
                lambda: [window["path"] for window in _app_windows(server, "files")] == ["/notes/plan%201.md?view"],
                timeout=15.0,
                poll_interval=0.1,
                error_message="no Files window opened on the linked file's view page",
            )
            (viewer,) = _app_windows(server, "files")
            client_id = _client_id(page)
            _bring_the_chat_over(page, server, client_id, viewer["id"])
            file_link.click(modifiers=["ControlOrMeta"])
            expect(page.locator(f'[data-window-id="{viewer["id"]}"]')).to_have_attribute(
                "data-focused", "true", timeout=15000
            )
            assert [window["id"] for window in _app_windows(server, "files")] == [viewer["id"]]

            _bring_the_chat_over(page, server, client_id, viewer["id"])
            chat.get_by_role("link", name="the preview").click(button="middle")
            wait_for(
                lambda: len(opened_urls) == 1,
                timeout=15.0,
                poll_interval=0.1,
                error_message="the app registered for open:url was never posted the link",
            )
            assert opened_urls == [{"type": "open:url", "client_id": client_id, "url": _LINKED_SERVICE_URL}]
            assert _chat_frame(page).url == chat_url
            assert page.context.pages == [page]


_NEWS_LABEL = "news-ab12cd34"


@pytest.mark.timeout(120, func_only=False)
@pytest.mark.parametrize("is_label_host_link", [False, True], ids=["backend_port", "label_host"])
def test_a_replys_link_to_a_registered_app_opens_that_apps_window_not_the_browser(
    tmp_path: Path, page: Page, is_label_host_link: bool
) -> None:
    """A reply's link to an app, either by the port-less ``http://<label>.localhost/`` address ``workspace-layout
    list`` gives an agent or by its backend's ``http://localhost:<port>`` URL, opens the app's own window at the
    link's path and query, and nothing is posted to the app that opens URLs."""
    opened_urls: list[dict[str, Any]] = []
    with (
        serve_app(message_handling_app([], "/unused", 200)) as news,
        serve_app(message_handling_app(opened_urls, _OPEN_URL_HANDLER_PATH, 200)) as url_opener,
    ):
        rows = (
            registry_row_toml("news", news.http_url, label=_NEWS_LABEL),
            registry_row_toml("browser", url_opener.http_url, message_handlers=[("open:url", _OPEN_URL_HANDLER_PATH)]),
        )
        origin = f"http://{_NEWS_LABEL}.localhost" if is_label_host_link else f"http://localhost:{news.port}"
        session_events = _question_and_reply_events(
            "uuid-app-link", "Where is the story?", f"It is in [the news app]({origin}/story/7?ref=chat)."
        )
        with _running_e2e_server(tmp_path, session_events=session_events, extra_rows=rows) as server:
            _open_fixture_chat_with_shell(page, server)
            chat = _chat(page)
            app_link = chat.get_by_role("link", name="the news app")
            expect(app_link).to_be_visible(timeout=15000)
            chat_url = _chat_frame(page).url

            app_link.click()
            wait_for(
                lambda: [window["path"] for window in _app_windows(server, "news")] == ["/story/7?ref=chat"],
                timeout=15.0,
                poll_interval=0.1,
                error_message="no news window opened at the linked path",
            )
            assert opened_urls == []
            assert _chat_frame(page).url == chat_url


# A folder whose name holds characters a URL spells in different ways: a space, parentheses, an apostrophe.
_ODD_FOLDER_NAME = "q4 (final)'s"
_FOLDER_LINK_SESSION_EVENTS = _question_and_reply_events(
    "uuid-folder", "Where did the report go?", f"It is in [the report folder](</{_ODD_FOLDER_NAME}>)."
)


@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_a_folder_link_raises_the_files_window_that_reached_the_folder_through_its_own_listing(
    tmp_path: Path, page: Page
) -> None:
    """A Files window that walked into a folder through its own listing is at the path as Files spells it; a chat link
    to that folder spells it the shell's way, and the two must agree so the link raises that window rather than
    opening a second one."""
    root = tmp_path / "viewer-root"
    (root / _ODD_FOLDER_NAME).mkdir(parents=True)
    with running_files(root) as files_url:
        rows = (files_registry_row(files_url),)
        with _running_e2e_server(tmp_path, session_events=_FOLDER_LINK_SESSION_EVENTS, extra_rows=rows) as server:
            _open_fixture_chat_with_shell(page, server)
            client_id = _client_id(page)
            opened = {"op": "open", "args": {"app": "files", "path": "/", "client": client_id}, "requester": None}
            assert _post_op(server, opened) == 200
            wait_for(
                lambda: len(_app_windows(server, "files")) == 1,
                timeout=15.0,
                poll_interval=0.1,
                error_message="the Files window never opened",
            )
            (viewer,) = _app_windows(server, "files")
            listing = page.frame_locator(f'iframe[data-live-page="{viewer["id"]}"]')
            listing.locator(f'[data-entry-path="/{_ODD_FOLDER_NAME}/"]').dblclick()
            wait_for(
                lambda: _app_windows(server, "files")[0]["path"] != "/",
                timeout=15.0,
                poll_interval=0.1,
                error_message="the Files window never reported the folder it walked into",
            )
            listed_path = _app_windows(server, "files")[0]["path"]

            _bring_the_chat_over(page, server, client_id, viewer["id"])
            _chat(page).get_by_role("link", name="the report folder").click()

            expect(page.locator(f'[data-window-id="{viewer["id"]}"]')).to_have_attribute(
                "data-focused", "true", timeout=15000
            )
            assert [(window["id"], window["path"]) for window in _app_windows(server, "files")] == [
                (viewer["id"], listed_path)
            ]


# the phone layout (plan-phone-interface.md, "The chat app")


_PHONE_VIEWPORT: ViewportSize = {"width": 393, "height": 852}
# A phone-shaped browser context, which the shell lays out as a phone: it reads the layout off the viewport's size
# and touch off the coarse pointer (as ``system_interface``'s own browser tests emulate one).
_MOBILE_CONTEXT_ARGS: dict[str, Any] = {
    "user_agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
    ),
    "viewport": _PHONE_VIEWPORT,
    "device_scale_factor": 2.625,
    "is_mobile": True,
    "has_touch": True,
}


def _open_narrow_chat_root(page: Page, server: RunningWorkspace, path: str = _FIXTURE_ROOT_PATH) -> None:
    """Open the chat root at a phone's size, at the chat app's own URL: its layout follows its own size whatever frames
    it, so the shell's phone layout is not what is under test here. With no touch emulated it is under a mouse."""
    page.set_viewport_size(_PHONE_VIEWPORT)
    page.goto(f"{server.chat_url}{path}")
    expect(page.locator('.chat-root[data-compact="true"]')).to_be_visible(timeout=15000)


def _emulate_touchscreen(page: Page) -> None:
    """Make the page's primary pointer a finger, which is what ``(pointer: coarse)`` reads."""
    page.context.new_cdp_session(page).send(
        "Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 1}
    )


def _open_phone_chat_root(page: Page, server: RunningWorkspace, path: str = _FIXTURE_ROOT_PATH) -> None:
    """Open the chat root at a phone's size on a touchscreen, which gives the drawer its finger's form; under a mouse
    it holds the rail's (``_open_narrow_chat_root``)."""
    _emulate_touchscreen(page)
    _open_narrow_chat_root(page, server, path)


def _dismiss_drawer_by_its_scrim(page: Page) -> None:
    """Tap the scrim where the drawer's panel does not cover it: the strip at the right edge."""
    page.mouse.click(_PHONE_VIEWPORT["width"] - 10, _PHONE_VIEWPORT["height"] // 2)


def _shown_chat_of_root(page: Page) -> FrameLocator:
    """The chat page the root opened at the chat app's own URL shows."""
    return page.frame_locator("iframe.chat-root-frame:not([hidden])")


def _selection_of(url: str) -> str | None:
    """The chat the root's URL selects."""
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("chat", [None])[0]


@pytest.mark.timeout(60, func_only=False)
def test_the_phone_layout_keeps_the_chat_list_in_a_drawer_over_the_chat(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """With nothing selected the drawer is open over an empty transcript that says to pick or start a chat; its rows
    are a finger's height (44px), picking one shows that chat under a header naming it and closes the drawer, the list
    button opens it again, and a tap on the scrim or a drag to the left dismisses it."""
    _open_phone_chat_root(page, e2e_server, "/")
    drawer = page.locator("[data-chat-drawer]")
    expect(drawer).to_be_visible()
    expect(page.locator(".chat-root-empty")).to_have_text("Pick a chat, or start a new one.")
    expect(drawer.locator(".chat-rail-new")).to_have_attribute("aria-label", "New chat")

    _dismiss_drawer_by_its_scrim(page)
    expect(drawer).to_have_count(0)
    expect(page.locator(".chat-header-title")).to_have_text("Chats")

    page.locator("[data-chat-header-list]").click()
    row = drawer.locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]')
    row_box = row.bounding_box()
    assert row_box is not None and row_box["height"] >= 44, row_box
    # Hovered first: Fortress replays a recorded human cursor trajectory for a pointer move, and
    # a click that moves the pointer from the list button to the row can land that glide's
    # points between the press and its release; its first point is back at the list button,
    # far left of the row, which the drawer reads as a drag that dismisses it and swallows the
    # tap. A hover plays the glide out before returning, so the click that follows moves nothing.
    row.hover()
    row.click()
    expect(drawer).to_have_count(0)
    expect(page.locator(".chat-header-title")).to_have_text("test-agent")
    expect(_shown_chat_of_root(page).locator(".message-user").first).to_contain_text("Hello agent!", timeout=15000)

    page.locator("[data-chat-header-list]").click()
    expect(drawer).to_be_visible()
    panel = page.locator(".chat-drawer-panel").bounding_box()
    assert panel is not None
    y = panel["y"] + panel["height"] / 2
    page.mouse.move(panel["x"] + panel["width"] - 40, y)
    page.mouse.down()
    page.mouse.move(panel["x"] + 40, y, steps=10)
    page.mouse.up()
    expect(drawer).to_have_count(0)


@pytest.mark.timeout(90, func_only=False)
def test_opening_the_phone_drawer_leaves_a_long_list_at_its_top_with_the_lounge_below_the_fold(
    tmp_path: Path, page: Page
) -> None:
    """A Lounge nobody has written in sits at the end of the list. Opening the drawer neither scrolls to it nor points
    its hint at it, and the hint stays owed; the Lounge explains itself at its composer once it is opened."""
    other_chats = [(f"agent-{index:032x}", f"Chat-{index}") for index in range(1, 31)]
    with _running_e2e_server(tmp_path, additional_agents=[*other_chats, (_LOUNGE_ID, "Lounge")]) as server:
        seed_agent_state(server.chat_state.agent_manager, _LOUNGE_ID, name="Lounge", harness=HarnessType.ROOM)
        _open_phone_chat_root(page, server)
        expect(_shown_chat_of_root(page).locator(".message-list").first).to_be_visible(timeout=15000)

        page.locator("[data-chat-header-list]").click()
        lounge_row = page.locator(f'[data-chat-drawer] .chat-rail-row[data-chat-id="{_LOUNGE_ID}"]')
        expect(lounge_row).to_have_count(1)
        # The hint waits for the drawer's slide, so it would be up two frames after the slide's end.
        page.locator(".chat-drawer-panel").evaluate(
            """async (panel) => {
                await Promise.allSettled(panel.getAnimations().map((animation) => animation.finished));
                for (let i = 0; i < 2; i++) await new Promise((resolve) => requestAnimationFrame(resolve));
            }"""
        )
        page.screenshot(path=str(tmp_path / "phone-drawer-long-list.png"))

        assert _box(lounge_row)["top"] > _PHONE_VIEWPORT["height"]
        assert page.locator("[data-chat-drawer] .chat-rail-list").evaluate("(list) => list.scrollTop") == 0
        expect(page.locator(".coach-mark")).to_have_count(0)
        assert page.evaluate(_LOUNGE_HINTS_SEEN_JS, _LOUNGE_HINT_KEYS) == [False, False]

        lounge_row.scroll_into_view_if_needed()
        lounge_row.hover()
        lounge_row.click()

        expect(_shown_chat_of_root(page).locator(".coach-mark .coach-mark-text")).to_have_text(
            _LOUNGE_COMPOSER_HINT_TEXT, timeout=15000
        )


@pytest.mark.timeout(60, func_only=False)
def test_a_narrow_window_under_a_mouse_opens_the_rail_in_the_drawer_at_its_dragged_width(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """Dragging the rail's edge in a wide window widens it and keeps the width; narrowed to a phone's width under a
    mouse, the list button opens the rail as it was, dense rows and "New chat" spelled out, at that width."""
    page.set_viewport_size({"width": 1200, "height": 800})
    page.goto(f"{e2e_server.chat_url}{_FIXTURE_ROOT_PATH}")
    rail = page.locator(".chat-rail")
    expect(rail).to_be_visible(timeout=15000)
    handle = page.locator(".chat-rail-resize").bounding_box()
    assert handle is not None
    x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 120, y, steps=10)
    page.mouse.up()
    expect(rail).to_have_attribute("style", "width: 300px;")

    _open_narrow_chat_root(page, e2e_server)
    page.locator("[data-chat-header-list]").click()
    drawer = page.locator("[data-chat-drawer]")
    expect(drawer).to_be_visible()
    expect(drawer.locator(".chat-rail-new")).to_have_text("New chat")
    # Under a mouse the rows keep the hover kebab (narrowed to nothing until hover), never the touch layout's
    # always-shown one.
    kebab_slot_widths = drawer.locator("[data-chat-row-menu]").evaluate_all(
        "kebabs => kebabs.map((kebab) => kebab.parentElement.getBoundingClientRect().width)"
    )
    assert kebab_slot_widths and all(width == 0 for width in kebab_slot_widths)
    panel = page.locator(".chat-drawer-panel").bounding_box()
    row = drawer.locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]').bounding_box()
    # The panel's box is measured in fractional pixels.
    assert panel is not None and abs(panel["width"] - 300) < 1, panel
    assert row is not None and row["height"] < 44, row


@pytest.mark.timeout(60, func_only=False)
def test_a_touchscreen_keeps_the_phone_layout_sideways_where_a_mouse_gets_the_rail(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """A phone turned sideways is wider than a mouse's narrow layout reaches, but it keeps the phone layout, by the
    shell's phone rule; the same window under a mouse shows the rail."""
    landscape: ViewportSize = {"width": _PHONE_VIEWPORT["height"], "height": _PHONE_VIEWPORT["width"]}
    page.set_viewport_size(landscape)
    page.goto(f"{e2e_server.chat_url}{_FIXTURE_ROOT_PATH}")
    expect(page.locator(".chat-root")).to_have_attribute("data-compact", "false", timeout=15000)

    _emulate_touchscreen(page)
    page.reload()
    expect(page.locator(".chat-root")).to_have_attribute("data-compact", "true", timeout=15000)


@pytest.mark.timeout(60, func_only=False)
def test_the_phone_header_kebab_renames_the_chat_on_screen(e2e_server: RunningWorkspace, page: Page) -> None:
    """The header's kebab offers what a right-click on the chat's row offers, verbs then reference rows, and its
    Rename is typed in place of the title and lands on the chat."""
    _open_phone_chat_root(page, e2e_server)
    expect(page.locator(".chat-header-title")).to_have_text("test-agent")

    page.locator("[data-chat-header-menu]").click()
    menu = page.locator(".chat-header-menu")
    expect(menu.locator("[data-menu-row]")).to_have_text(
        ["Rename", "Restart chat", "Delete chat", "Copy reference", "Explain...", "Modify..."]
    )
    menu.locator('[data-menu-row="rename"]').click()
    field = page.locator(".chat-header .chat-rail-rename-input")
    expect(field).to_be_focused()
    field.fill("Phone rename")
    field.press("Enter")

    expect(page.locator(".chat-header-title")).to_have_text("Phone rename", timeout=15000)
    # The header shows the name at once; the chat takes it when the rename lands.
    wait_until_true(
        lambda: (snapshot := e2e_server.chat_state.agent_manager.get_chat_snapshot(FIXTURE_AGENT_ID)) is not None
        and snapshot.title == "Phone rename",
        timeout_seconds=15.0,
        what="the chat to take the name typed in the header",
    )


@pytest.mark.timeout(60, func_only=False)
def test_an_empty_phone_composer_stays_one_line_under_a_placeholder_too_wide_for_it(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """On a phone, a working agent's composer shows its stop button and the placeholder "Type to queue more
    messages...", which is wider than the box left beside its buttons. The empty composer keeps its buttons beside
    the box, one line tall, and cuts the placeholder short rather than wrapping it."""
    # The agent's turn is under way: its transcript ends with the message it took, which is what the chat app reads
    # the working state from.
    _append_user_turn(e2e_server.session_file, "phone-composer-u-1", "Build me a habit tracker")
    _open_phone_chat_root(page, e2e_server)
    chat = page.frame_locator(f'iframe.chat-root-frame[data-chat-id="{FIXTURE_AGENT_ID}"]')
    textarea = chat.locator(".message-input-textbox")
    expect(textarea).to_have_attribute("placeholder", "Type to queue more messages...", timeout=15000)
    expect(chat.locator(".message-input-stop-button")).to_be_visible()

    expect(chat.locator(".message-input-row")).not_to_have_attribute("data-stacked", "")
    line_height_px = textarea.evaluate("(box) => parseFloat(getComputedStyle(box).lineHeight)")
    assert textarea.evaluate("(box) => box.clientHeight - box.scrollHeight") == 0
    assert _box(textarea)["bottom"] - _box(textarea)["top"] < 2 * line_height_px

    # A draft as wide as the placeholder is text, and still wraps under the buttons.
    textarea.fill("Type to queue more messages...")
    expect(chat.locator(".message-input-row")).to_have_attribute("data-stacked", "")
    textarea.fill("")
    expect(chat.locator(".message-input-row")).not_to_have_attribute("data-stacked", "")


@pytest.mark.timeout(60, func_only=False)
def test_a_phone_send_closes_the_keyboard_and_leaves_it_closed(e2e_server: RunningWorkspace, page: Page) -> None:
    """On a phone, a tap on the send button sends and lets go of the composer's focus, which closes the on-screen
    keyboard and gives the screen to the reply. Nothing focuses the composer again, which would open the keyboard
    again."""
    messenger = e2e_server.chat_state.agent_manager._messenger
    assert isinstance(messenger, RecordingMngrMessenger)
    _open_phone_chat_root(page, e2e_server)
    chat = page.frame_locator(f'iframe.chat-root-frame[data-chat-id="{FIXTURE_AGENT_ID}"]')
    textarea = chat.locator(".message-input-textbox")
    textarea.fill("Hello from the phone")
    textarea.evaluate(
        "(box) => { window.__focusGains = 0; box.addEventListener('focus', () => { window.__focusGains += 1; }); }"
    )

    chat.get_by_role("button", name="Send message").click()

    wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, "Hello from the phone")], timeout=10.0)
    expect(textarea).to_have_value("")
    expect(textarea).not_to_be_focused()
    # Long enough for the frame a refocus would wait for.
    page.wait_for_timeout(500)
    expect(textarea).not_to_be_focused()
    assert textarea.evaluate("() => window.__focusGains") == 0


def _hold_chat_verb(page: Page, verb: str) -> list[Route]:
    """Keep every POST of ``verb`` from reaching the chat app; the list fills with them as they are sent."""
    held: list[Route] = []
    page.route(f"**/api/chats/*/{verb}", lambda route: held.append(route))
    return held


def _refuse_held_verb(page: Page, held: list[Route], detail: str) -> None:
    """Answer the verb ``_hold_chat_verb`` held as the chat app does a refusal.

    Polled through the page: a route reaches ``held`` only while Playwright is running."""
    for _ in range(150):
        if held:
            held.pop().fulfill(status=500, content_type="application/json", body=json.dumps({"detail": detail}))
            return
        page.wait_for_timeout(100)
    raise TimeoutError("the verb never reached the route that holds it")


def _expect_window_title_to_follow_a_refused_rename(page: Page, row: Locator, title: str) -> None:
    """Rename ``row`` away from ``title``: the window takes the typed name ahead of the chat app, and a refusal gives
    ``title`` back."""
    expect(page).to_have_title(title, timeout=15000)
    held = _hold_chat_verb(page, "rename")

    row.dblclick()
    field = page.locator(".chat-rail-rename-input")
    field.fill("Typed name")
    field.press("Enter")

    expect(page).to_have_title("Typed name")
    _refuse_held_verb(page, held, "the name is taken")
    expect(page).to_have_title(title)
    toast = page.locator("[data-toast]")
    expect(toast).to_contain_text(f'Couldn\'t rename "{title}" to "Typed name".')
    expect(toast.locator(".see-details-text")).to_contain_text("the name is taken")


@pytest.mark.timeout(60, func_only=False)
def test_a_rename_reaches_the_window_title_before_the_chat_app_answers(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """The window takes the typed name as the list does, and gives it back on a refusal."""
    page.goto(f"{e2e_server.chat_url}{_FIXTURE_ROOT_PATH}")
    row = page.locator(f'.chat-rail-row[data-chat-id="{FIXTURE_AGENT_ID}"]')

    _expect_window_title_to_follow_a_refused_rename(page, row, "test-agent")


@pytest.mark.timeout(60, func_only=False)
def test_a_chat_with_no_agent_yet_wears_its_name_and_a_rename_in_the_window_title(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """A chat awaiting its first send has only a provisional record, whose name the window shows as the list does."""
    e2e_server.chat_state.agent_manager.remove_agent(FIXTURE_AGENT_ID)
    page.goto(f"{e2e_server.chat_url}/")
    row = page.locator(".chat-rail-row")
    expect(row).to_have_count(1, timeout=15000)

    _expect_window_title_to_follow_a_refused_rename(page, row, row.locator(".chat-rail-title").inner_text())


@pytest.mark.timeout(60, func_only=False)
def test_a_refused_new_chat_is_told_in_a_toast_whose_try_again_is_its_only_retry_advice(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """New chat refused with no sentence of the chat app's own: the toast names what failed and offers Try again, so
    its sentence does not say to try again too."""

    def refuse(route: Route) -> None:
        route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "mngr create failed"}))

    # With an account selected the button creates the chat, without one it asks for the chat awaiting a provider:
    # either is refused.
    page.route("**/api/chats/create", refuse)
    page.route("**/api/chats/awaiting", refuse)
    page.goto(f"{e2e_server.chat_url}{_FIXTURE_ROOT_PATH}")
    expect(page.locator(".chat-rail-row")).to_have_count(1, timeout=15000)

    page.locator(".chat-rail-new").first.click()

    toast = page.locator("[data-toast]")
    expect(toast.locator(".toast-message")).to_have_text("The new chat couldn't be started.")
    expect(toast.get_by_role("button", name="Try again")).to_be_visible()


@pytest.mark.timeout(60, func_only=False)
def test_deleting_the_last_chat_empties_the_list_at_once_and_a_refusal_brings_the_chat_back(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """The last chat leaves the list and the selection the moment its delete is confirmed, and no new chat is asked
    for while the delete is on its way, since the chat could yet come back. A refusal puts it back on screen and says
    so in a lasting toast naming the chat, with the chat app's reason behind See details. The question before it is
    the workspace's own dialog, not the browser's."""
    dialogs: list[str] = []
    awaiting_requests: list[str] = []

    def record_and_dismiss(dialog: Dialog) -> None:
        dialogs.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", record_and_dismiss)
    page.on(
        "request",
        lambda request: awaiting_requests.append(request.url) if request.url.endswith("/api/chats/awaiting") else None,
    )
    page.goto(f"{e2e_server.chat_url}{_FIXTURE_ROOT_PATH}")
    rows = page.locator(".chat-rail-row")
    expect(rows).to_have_count(1, timeout=15000)
    held = _hold_chat_verb(page, "destroy")

    rows.first.click(button="right")
    page.locator('.chat-rail-menu [data-menu-row="delete"]').click()
    expect(rows).to_have_count(1)
    page.locator(".destroy-dialog-btn-destroy").click()

    expect(rows).to_have_count(0)
    expect(page.locator(".chat-root-empty")).to_be_visible()
    assert _selection_of(page.url) is None

    _refuse_held_verb(page, held, "mngr failed")

    expect(rows).to_have_count(1)
    expect(page.locator(".chat-root-empty")).to_have_count(0)
    assert _selection_of(page.url) == FIXTURE_AGENT_ID
    toast = page.locator("[data-toast]")
    expect(toast).to_contain_text("It's still here.")
    expect(toast.locator(".see-details-text")).to_contain_text("mngr failed")
    expect(page.locator(".modal-card")).to_have_count(0)
    assert dialogs == []
    assert awaiting_requests == []


@pytest.mark.timeout(60, func_only=False)
def test_deleting_the_only_chat_while_it_awaits_its_first_send_opens_a_new_one(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """The chat an empty list opened can itself be deleted: the root asks again once it is gone, is handed a new chat
    rather than that one, and the deleted chat's frame goes with it."""
    e2e_server.chat_state.agent_manager.remove_agent(FIXTURE_AGENT_ID)
    page.goto(f"{e2e_server.chat_url}/")
    rows = page.locator(".chat-rail-row")
    expect(rows).to_have_count(1, timeout=15000)
    deleted_chat_id = rows.first.get_attribute("data-chat-id")
    assert deleted_chat_id is not None

    rows.first.click(button="right")
    page.locator('.chat-rail-menu [data-menu-row="delete"]').click()
    page.locator(".destroy-dialog-btn-destroy").click()

    new_row = page.locator(f'.chat-rail-row:not([data-chat-id="{deleted_chat_id}"])')
    expect(new_row).to_have_count(1, timeout=15000)
    expect(rows).to_have_count(1)
    new_chat_id = new_row.get_attribute("data-chat-id")
    assert new_chat_id is not None
    expect(page).to_have_url(f"{e2e_server.chat_url}{chat_root_path(ChatId(new_chat_id))}")
    expect(page.locator(f'iframe.chat-root-frame[data-chat-id="{deleted_chat_id}"]')).to_have_count(0)


@pytest.mark.timeout(60, func_only=False)
def test_a_drawer_row_kebab_stops_that_chat(tmp_path: Path, page: Page) -> None:
    """Each row in the drawer carries a kebab with the right-click menu's verbs; its Stop chat stops that row's chat,
    not the one on screen, and picks nothing."""
    with _running_e2e_server(tmp_path, additional_agents=((_SECOND_AGENT_ID, "Second-chat"),)) as server:
        _open_phone_chat_root(page, server)
        page.locator("[data-chat-header-list]").click()
        page.locator(f'[data-chat-row-menu="{_SECOND_AGENT_ID}"]').click()
        menu = page.locator(".chat-rail-menu")
        expect(menu.locator("[data-menu-row]")).to_have_text(
            ["Rename", "Make main chat", "Restart chat", "Stop chat", "Delete chat"]
        )

        with page.expect_response(
            lambda response: response.request.method == "POST" and "/stop" in response.url
        ) as stopped:
            menu.locator('[data-menu-row="stop"]').click()
        assert stopped.value.url.endswith(f"/api/chats/{_SECOND_AGENT_ID}/stop")
        assert stopped.value.status == 200
        expect(page.locator("[data-chat-drawer]")).to_be_visible()
        assert _selection_of(page.url) == FIXTURE_AGENT_ID


@pytest.mark.timeout(60, func_only=False)
def test_the_phone_composer_settings_button_opens_the_model_menu_with_effort_segments_and_source_view(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """On a phone the model chip leaves the under-bar for a settings button at the composer's left; its menu carries
    the effort as segments, whose press sets the chat's effort, the Source view switch as a row, and submenus that
    slide in over the card and back."""
    model_state = get_model_state_path(HarnessType.CLAUDE, e2e_server.agent_info.agent_state_dir)
    model_state.write_text(json.dumps({"model": "claude-opus-5-5", "effort": "high", "fast": False}))
    e2e_server.chat_state.agent_manager.refresh_model_choice(FIXTURE_AGENT_ID)
    _open_phone_chat_root(page, e2e_server)
    chat = _shown_chat_of_root(page)
    expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
    expect(chat.locator(".composer-under-bar .model-selector-trigger")).to_have_count(0)
    expect(chat.locator(".composer-under-bar .terminal-view-toggle")).to_have_count(0)

    chat.locator("[data-composer-settings]").click()
    menu = chat.locator(".model-provider-menu--compact")
    expect(menu).to_be_visible()
    segments = menu.locator('[role="radiogroup"][aria-label="Reasoning effort"] [data-effort-level]')
    expect(segments).to_have_text(["Low", "Medium", "High", "Xhigh", "Max"])
    expect(menu.locator('[data-effort-level="high"]')).to_have_attribute("aria-checked", "true")
    expect(menu.locator('[data-menu-row="source-view"] [role="switch"]')).to_have_attribute("aria-checked", "false")
    expect(menu.locator('input[type="range"]')).to_have_count(0)

    with page.expect_request(lambda request: request.method == "POST" and request.url.endswith("/model")) as picked:
        menu.locator('[data-effort-level="max"]').click()
    assert json.loads(picked.value.post_data or "{}")["effort"] == "max"

    menu.locator('[data-menu-row="providers"]').click()
    expect(menu.locator("[data-menu-track]")).to_have_attribute("data-menu-track", "submenu")
    expect(menu.locator("text=+ Add a provider")).to_be_visible()
    menu.locator("[data-menu-track-back]").click()
    expect(menu.locator("[data-menu-track]")).to_have_attribute("data-menu-track", "menu")

    menu.locator('[data-menu-row="source-view"] [role="switch"]').click()
    expect(menu).to_have_count(0)
    expect(chat.locator(".composer-under-bar .terminal-view-toggle")).to_have_attribute("aria-checked", "true")


@pytest.mark.timeout(60, func_only=False)
def test_the_phone_model_menu_shows_a_pi_chats_model_search_inside_the_card(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Pi chat's Model submenu opens on its search field, which takes focus; the slide still lands on the
    submenu's pane, so the back row and the field sit inside the card rather than a pane to its side."""
    model_ids = [f"vendor/model-{index}" for index in range(12)]
    put_stand_in_pi_on_path(tmp_path, "openrouter", model_ids, monkeypatch)
    with _running_e2e_server(tmp_path) as server:
        manager = server.chat_state.agent_manager
        seed_agent_state(
            manager,
            FIXTURE_AGENT_ID,
            name=server.agent_info.name,
            labels={"account": server.account_ids[0]},
            harness=HarnessType.PI_CODING,
        )
        manager._ensure_activity_tracking(FIXTURE_AGENT_ID)
        model_state = get_model_state_path(HarnessType.PI_CODING, server.agent_info.agent_state_dir)
        model_state.parent.mkdir(parents=True, exist_ok=True)
        model_state.write_text(json.dumps({"model": "openrouter/vendor/model-3", "effort": "high", "fast": False}))
        manager.refresh_model_choice(FIXTURE_AGENT_ID)
        _open_phone_chat_root(page, server)
        chat = _shown_chat_of_root(page)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)

        chat.locator("[data-composer-settings]").click()
        menu = chat.locator(".model-provider-menu--compact")
        expect(menu.locator('[data-menu-row="model"]')).to_contain_text("openrouter/vendor/model-3")
        menu.locator('[data-menu-row="model"]').click()
        expect(menu.locator("[data-menu-track]")).to_have_attribute("data-menu-track", "submenu")
        search = menu.locator('input[placeholder="Search models"]')
        expect(search).to_be_focused()
        expect(menu.locator("button", has_text="openrouter/vendor/model-11")).to_be_attached()

        track = menu.locator("[data-menu-track]")
        # Measured once the slide has landed: mid-slide the pane is still on its way in from the side.
        track.locator(".sliding-menu-track").evaluate("el => Promise.all(el.getAnimations().map((a) => a.finished))")
        card = track.bounding_box()
        assert card is not None
        for shown in (menu.locator("[data-menu-track-back]"), search):
            box = shown.bounding_box()
            assert box is not None
            assert card["x"] <= box["x"] and box["x"] + box["width"] <= card["x"] + card["width"] + 1
        assert track.evaluate("element => element.scrollLeft") == 0


@pytest.mark.timeout(60, func_only=False)
def test_hovering_the_fast_mode_row_says_what_fast_mode_is(e2e_server: RunningWorkspace, page: Page) -> None:
    """A user who has never heard of fast mode learns what it is, and that it costs more, by hovering its row in the
    model card."""
    model_state = get_model_state_path(HarnessType.CLAUDE, e2e_server.agent_info.agent_state_dir)
    model_state.write_text(json.dumps({"model": "claude-opus-5-5", "effort": "high", "fast": False}))
    e2e_server.chat_state.agent_manager.refresh_model_choice(FIXTURE_AGENT_ID)
    _open_fixture_chat(page, e2e_server)
    chat = _chat(page)
    chat.locator(".model-selector-trigger").click()
    chat.locator('[data-menu-row="fast"]').hover()
    expect(chat.locator(".hover-tooltip")).to_have_text(
        "Fast mode makes the model reply faster. It's the same model, just as smart, only quicker. It costs more to "
        "run, so turn it on when speed matters and leave it off otherwise.",
        timeout=5000,
    )


@pytest.mark.timeout(60, func_only=False)
def test_a_draft_typed_on_the_phone_is_back_after_a_reload(e2e_server: RunningWorkspace, page: Page) -> None:
    """An unsent message survives the page going away, which is what lets the phone mount only the window it shows."""
    _open_phone_chat_root(page, e2e_server)
    textbox = _shown_chat_of_root(page).locator(".message-input-textbox")
    expect(textbox).to_be_visible(timeout=15000)
    textbox.fill("Half a thought, typed on a phone")

    page.reload()
    expect(_shown_chat_of_root(page).locator(".message-input-textbox")).to_have_value(
        "Half a thought, typed on a phone", timeout=15000
    )


# Playwright has no soft keyboard. To the chat a phone's keyboard is a shorter window, which the root's `100svh`
# follows (phone-layout.md), so the window getting this much shorter stands in for one opening.
_SOFT_KEYBOARD_PX = 336

# The transcript row that the transcript's bottom edge cuts through or sits under.
_ROW_AT_TRANSCRIPT_BOTTOM_JS = """
() => {
  const el = document.querySelector('.transcript-scroll');
  const edgePx = el.getBoundingClientRect().bottom;
  return Array.from(el.querySelectorAll('.message-list > [id]')).reverse()
    .find((row) => row.getBoundingClientRect().top < edgePx).id;
}
"""

# Record how far a row's top sits above the composer each time the transcript's viewport is resized, as it will be
# painted (see _START_RESIZE_GAP_RECORDER_JS).
_START_ROW_DISTANCE_RECORDER_JS = """
(rowId) => {
  const el = document.querySelector('.transcript-scroll');
  const composer = document.querySelector('.message-input-box');
  window.__rowDistances = [];
  window.__rowDistanceObserver = new ResizeObserver(() => {
    const row = document.getElementById(rowId);
    window.__rowDistances.push(composer.getBoundingClientRect().top - row.getBoundingClientRect().top);
  });
  window.__rowDistanceObserver.observe(el);
}
"""
_STOP_ROW_DISTANCE_RECORDER_JS = "() => { window.__rowDistanceObserver.disconnect(); return window.__rowDistances; }"

_AFTER_TWO_FRAMES_JS = (
    "async () => { for (let frame = 0; frame < 2; frame++) await new Promise((r) => requestAnimationFrame(r)); }"
)


def _tap(page: Page, locator: Locator) -> None:
    """A finger's tap at the middle of ``locator``, on the touchscreen ``_emulate_touchscreen`` gave the page."""
    box = _box(locator)
    point = {"x": (box["left"] + box["right"]) / 2, "y": (box["top"] + box["bottom"]) / 2}
    session = page.context.new_cdp_session(page)
    session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    session.detach()


def _move_soft_keyboard(page: Page, frame: Frame, is_up: bool) -> None:
    """Open or close the stand-in keyboard, and wait for the transcript's redraw at its new height."""
    height_before_px = frame.evaluate("() => document.querySelector('.transcript-scroll').clientHeight")
    window_height_px = _PHONE_VIEWPORT["height"] - (_SOFT_KEYBOARD_PX if is_up else 0)
    page.set_viewport_size({"width": _PHONE_VIEWPORT["width"], "height": window_height_px})
    frame.wait_for_function(
        "(heightPx) => document.querySelector('.transcript-scroll').clientHeight !== heightPx",
        arg=height_before_px,
        timeout=5000,
    )
    frame.evaluate(_AFTER_TWO_FRAMES_JS)


def _row_distance_above_composer(chat: FrameLocator, row_id: str) -> float:
    return _box(chat.locator(".message-input-box"))["top"] - _box(chat.locator(f'[id="{row_id}"]'))["top"]


def _assert_keyboard_keeps_row_above_composer(page: Page, chat: FrameLocator, frame: Frame, row_id: str) -> None:
    """Open the keyboard, then close it: before every paint and after each redraw, the row sits as far above the
    composer as it did."""
    distance_px = _row_distance_above_composer(chat, row_id)
    frame.evaluate(_START_ROW_DISTANCE_RECORDER_JS, row_id)
    # The recorder's first observation, of the view before the keyboard, lands on the next frame.
    frame.evaluate(_AFTER_TWO_FRAMES_JS)
    for is_up in (True, False):
        _move_soft_keyboard(page, frame, is_up)
        assert abs(_row_distance_above_composer(chat, row_id) - distance_px) <= 1, (
            f"the keyboard {'opening' if is_up else 'closing'} moved row {row_id} from {distance_px}px above the "
            f"composer to {_row_distance_above_composer(chat, row_id)}px"
        )
    painted_distances_px = frame.evaluate(_STOP_ROW_DISTANCE_RECORDER_JS)
    assert len(painted_distances_px) >= 3, f"the transcript was not resized twice: {painted_distances_px}"
    assert all(abs(painted_px - distance_px) <= 1 for painted_px in painted_distances_px), (
        f"row {row_id} was painted away from {distance_px}px above the composer: {painted_distances_px}"
    )


@pytest.mark.timeout(120, func_only=False)
def test_the_phone_keyboard_keeps_what_sat_just_above_the_composer_there(tmp_path: Path, page: Page) -> None:
    """On a touchscreen the soft keyboard opening keeps the message that sat just above the composer just above it,
    already in the frame that first paints the shorter transcript, whether the reader is at the newest message after a
    tap on the transcript (which stops it following) or scrolled up into the history; closing it does the same."""
    with _running_e2e_server(tmp_path, session_events=_make_long_conversation_events(60)) as server:
        _open_phone_chat_root(page, server)
        chat = _shown_chat_of_root(page)
        frame = _chat_frame(page)
        frame.wait_for_function(
            "() => { const el = document.querySelector('.transcript-scroll'); "
            "return el && el.scrollHeight > el.clientHeight * 4 "
            "&& el.scrollHeight - el.scrollTop - el.clientHeight <= 1; }",
            timeout=15000,
        )
        last_reply = chat.locator(".message-assistant", has_text="reply-59")

        _tap(page, last_reply)
        _assert_keyboard_keeps_row_above_composer(page, chat, frame, frame.evaluate(_ROW_AT_TRANSCRIPT_BOTTOM_JS))
        assert frame.evaluate(_TRANSCRIPT_AT_BOTTOM_JS), "the newest message left the bottom of the transcript"

        frame.evaluate("() => { document.querySelector('.transcript-scroll').scrollTop -= 1500; }")
        frame.evaluate(_AFTER_TWO_FRAMES_JS)
        _assert_keyboard_keeps_row_above_composer(page, chat, frame, frame.evaluate(_ROW_AT_TRANSCRIPT_BOTTOM_JS))


# the onboarding checklist, opened by the shell once the agent has worked a while and as the tour ends, and asking the
# shell and the chat for its pointers and the tour

_CHECKLIST_APP_NAME = "onboarding-checklist"
_CHECKLIST_LABELS = [
    "Take a quick tour",
    "Build an app",
    "Connect your data",
    "Access Studio on mobile",
    "Work in parallel",
]
_TOUR_CARD_IDS_BEFORE_THE_LAST = [
    "agent",
    "workspace",
    "providers",
    "connect",
    "security",
    "share",
    "devices",
    "feedback",
]
_TOUR_LAST_CARD_PARAGRAPHS = [
    "You\u2019re all set!",
    "Try something from your checklist, or just ask me anything.",
    "Replay this anytime: \u201cShow me around\u201d, in the launcher.",
]
_NEW_CHAT_COACH_TEXT = (
    "Start a new chat here any time. Each chat has its own agent, so several can work for you at once."
)
_DESKTOP_VIEWPORT: ViewportSize = {"width": 1440, "height": 900}

# Whether the window is drawn where the shell opens the checklist's, to within two pixels: in the backdrop's
# bottom-left corner, 2% of its width in from its left and 2% of its height up from its bottom (``OPEN_CORNER_INSET``).
_WINDOW_IS_AT_THE_BOTTOM_LEFT_JS = """
(windowId) => {
  const backdrop = document.querySelector('[data-backdrop-area]')?.getBoundingClientRect();
  const box = document.querySelector(`[data-window-id="${windowId}"]`)?.getBoundingClientRect();
  if (backdrop === undefined || box === undefined) return false;
  const near = (actual, expected) => Math.abs(actual - expected) <= 2;
  return (
    near(box.x, backdrop.x + 0.02 * backdrop.width) &&
    near(box.width, 260) &&
    near(box.bottom, backdrop.bottom - 0.02 * backdrop.height)
  );
}
"""

# Whether the window is the focused one and drawn over every other window on the desktop.
_WINDOW_IS_IN_FRONT_JS = """
(windowId) => {
  const stackLevel = (element) => Number(getComputedStyle(element).zIndex);
  const own = document.querySelector(`[data-window-id="${windowId}"]`);
  if (own === null || own.getAttribute('data-focused') !== 'true') return false;
  return [...document.querySelectorAll('[data-window-id]')].every(
    (other) => other === own || stackLevel(other) < stackLevel(own),
  );
}
"""

# Every window's box by its id.
_WINDOW_BOXES_JS = """
() => Object.fromEntries([...document.querySelectorAll('[data-window-id]')].map((element) => {
  const box = element.getBoundingClientRect();
  return [element.getAttribute('data-window-id'), [box.x, box.y, box.width, box.height]];
}))
"""


def _is_checklist_frontend_built() -> bool:
    return (CHECKLIST_STATIC_DIRECTORY / "index.html").is_file()


_needs_the_checklist_frontend = pytest.mark.skipif(
    not _is_checklist_frontend_built(),
    reason="The onboarding checklist's frontend is not built (run `npm run build` in system/); skipping e2e.",
)


@contextmanager
def _running_onboarding_workspace(tmp_path: Path) -> Generator[RunningWorkspace, None, None]:
    """The shell, the chat (pinned, as its manifest pins it) and the onboarding checklist served together, the
    checklist and the chat registered for the onboarding messages their manifests declare."""
    checklist_manifest = load_manifest(_TEMPLATE_ROOT / "system/apps/onboarding_checklist/app.toml")
    chat_manifest = load_manifest(_TEMPLATE_ROOT / "system/apps/chat/app.toml")
    checklist = create_checklist_app(
        CHECKLIST_STATIC_DIRECTORY,
        lambda: read_checklist_items(lambda: has_user_built_app(_TEMPLATE_ROOT, registry_path()), None),
    )
    with serve_app(checklist) as served:
        checklist_row = registry_row_toml(
            str(checklist_manifest.name),
            served.http_url,
            is_system=checklist_manifest.system,
            display_name=str(checklist_manifest.display_name),
            seeds_shortcuts=checklist_manifest.seeds_shortcuts,
            default_shortcuts=[("open", "focus")],
            window=checklist_manifest.window,
            shown_message_handlers=[
                (str(handler.type), str(handler.show), [str(page) for page in handler.showing])
                for handler in checklist_manifest.message_handlers
                if handler.show is not None
            ],
            reloaded_when_raised_types=[
                str(handler.type) for handler in checklist_manifest.message_handlers if handler.reload_when_raised
            ],
        )
        with running_workspace(
            tmp_path,
            extra_rows=(checklist_row,),
            is_chat_pinned=True,
            chat_message_handlers=[
                (str(handler.type), str(handler.path))
                for handler in chat_manifest.message_handlers
                if str(handler.type).startswith("onboarding:") and handler.path is not None
            ],
        ) as server:
            yield server


@contextmanager
def _new_onboarding_workspace(tmp_path: Path) -> Generator[RunningWorkspace, None, None]:
    """The onboarding workspace as the bootstrap leaves a new one, with the owner past the provider page. In a
    workspace that is not new, the tour reads as seen, so the owner's page records it finished and the checklist's
    tour item is checked from the start."""
    with _running_onboarding_workspace(tmp_path) as server:
        server.state_dir.mkdir(parents=True, exist_ok=True)
        # A new workspace: the bootstrap marked it on its first boot, so the checklist may come up by itself and
        # the owner's first arrival is logged.
        (server.state_dir / OFFER_TOUR_FILENAME).touch()
        (server.state_dir / LOG_OWNER_ARRIVAL_FILENAME).touch()
        # The owner has left the provider page, which holds the checklist and the tour for a reason of its own.
        finish_provider_step(server.chat_state.agent_manager.chat_files_root)
        yield server


def _size_the_page_for_the_tour(page: Page) -> None:
    """Give the page a desktop's size, and refuse the pictures a card may show, the one thing a card can load from
    outside the workspace."""
    page.set_viewport_size(_DESKTOP_VIEWPORT)
    page.route("https://onboarding-media.imbueminds.com/**", lambda route: route.abort())


# The shell's query parameter that sets how long the agent works before the checklist comes up by itself. The tests
# here are about what comes up and what holds it back, so they have it come up as soon as the agent works; the
# length of the wait is the shell's unit tests' to pin.
_CHECKLIST_AT_ONCE_QUERY = "?checklist_wait_ms=0"
# The shell's query parameter for how long the agent works before the checklist comes up (``checklistWaitFromSearch``).
_CHECKLIST_WAIT_QUERY_PARAM = "checklist_wait_ms"


def _land_on_the_desktop(page: Page, server: RunningWorkspace) -> None:
    _size_the_page_for_the_tour(page)
    _land(page, server, _CHECKLIST_AT_ONCE_QUERY)


def _start_the_tour(page: Page) -> Locator:
    """Run the tour from the launcher's row; the tour's box, on its first card."""
    page.locator("[data-launcher-field] textarea").click()
    page.locator("[data-launcher-overlay] [data-tour-row]").click()
    card = page.locator("[data-tour-card]")
    expect(card).to_have_attribute("data-tour-card", "agent", timeout=10000)
    return card


# For each tour card about a control of the chat's, the control it points at.
_TOUR_CARD_CHAT_CONTROLS = {"providers": "model-picker", "connect": "composer-plus"}


def _wait_for_the_tour_card_at_what_it_is_about(page: Page, card_id: str) -> None:
    """A card about a control of the chat's stands by the chat's window until the chat's page says where the control
    is, and slides to it then. Its Next is pressed once it is there with its words shown, as a person would: a press
    sent as the card leaves lands in the page that was under it, and no card follows."""
    control = _TOUR_CARD_CHAT_CONTROLS.get(card_id)
    if control is not None:
        expect(page.locator(f'[data-tour-ring="{control}"]')).to_be_visible(timeout=10000)
    _wait_for_the_tour_box_in_place(page)


def _press_next_through_the_tour(page: Page, card: Locator, until_card_id: str) -> None:
    """Press Next on each card in turn, from the one shown, until the card with ``until_card_id`` is the one shown."""
    card_ids = [*_TOUR_CARD_IDS_BEFORE_THE_LAST, "done"]
    shown_card_id = card.get_attribute("data-tour-card")
    assert shown_card_id is not None and shown_card_id in card_ids, f"the tour shows no card it has: {shown_card_id}"
    for card_id in card_ids[card_ids.index(shown_card_id) :]:
        expect(card).to_have_attribute("data-tour-card", card_id)
        if card_id == until_card_id:
            return
        _wait_for_the_tour_card_at_what_it_is_about(page, card_id)
        card.locator("[data-tour-next]").click()
    raise AssertionError(f"the tour has no card {until_card_id}")


def _avatar_entry(page: Page) -> Locator:
    """The agent's avatar, floating over the desktop."""
    return page.locator('[data-floating-entries] [data-pinned-entry][data-entry-style="avatar"]')


def _pinned_chat_window_id(server: RunningWorkspace) -> str:
    (window,) = [window for window in _chat_windows(server) if window["is_pinned"]]
    return str(window["id"])


def _checklist_window_id(server: RunningWorkspace, timeout_seconds: float = 15.0) -> str:
    wait_until_true(
        lambda: len(_app_windows(server, _CHECKLIST_APP_NAME)) == 1,
        timeout_seconds,
        "the checklist's one window opening",
    )
    return str(_app_windows(server, _CHECKLIST_APP_NAME)[0]["id"])


def _open_the_checklist_from_the_launcher(page: Page, server: RunningWorkspace) -> str:
    """Run the checklist's launcher row; the id of the window it opens."""
    page.locator("[data-launcher-field] textarea").click()
    page.locator(f'[data-launcher-overlay] [data-launch="{_CHECKLIST_APP_NAME}:open"]').click()
    return _checklist_window_id(server)


def _page_of_window(page: Page, window_id: str) -> FrameLocator:
    return page.frame_locator(f'iframe[data-live-page="{window_id}"]')


def _wait_for_window_at_the_bottom_left(page: Page, window_id: str) -> None:
    page.wait_for_function(_WINDOW_IS_AT_THE_BOTTOM_LEFT_JS, arg=window_id, timeout=15000)


def _wait_for_checklist_fitted_to_its_list(page: Page, window_id: str) -> None:
    """Wait until the checklist's window shows its whole list and nothing below it: the window's content area is
    as tall as the page's list."""

    def is_fitted() -> bool:
        content_area = page.locator(f'[data-window-id="{window_id}"] [data-window-content]').bounding_box()
        listed = _page_of_window(page, window_id).locator("[data-checklist-content]").bounding_box()
        return content_area is not None and listed is not None and abs(content_area["height"] - listed["height"]) <= 2

    wait_until_true(is_fitted, 15.0, "the checklist's window fitting its list")


def _wait_for_window_in_front(page: Page, window_id: str) -> None:
    page.wait_for_function(_WINDOW_IS_IN_FRONT_JS, arg=window_id, timeout=15000)


def _bring_window_in_front(page: Page, window_id: str) -> None:
    """Click the taskbar entry of a window that stands behind another, and wait for the window in front."""
    _taskbar_entry(page, window_id).click()
    _wait_for_window_in_front(page, window_id)


def _wait_for_the_checklist_at_the_bottom_left(page: Page, checklist_id: str) -> None:
    """Wait until the checklist's window lists its items, fitted to them, at the desktop's bottom-left, in front."""
    expect(_page_of_window(page, checklist_id).locator("[data-checklist-item]")).to_have_text(
        _CHECKLIST_LABELS, timeout=15000
    )
    _wait_for_checklist_fitted_to_its_list(page, checklist_id)
    _wait_for_window_at_the_bottom_left(page, checklist_id)
    _wait_for_window_in_front(page, checklist_id)


def _open_the_checklist_with_its_tour_item_not_done(page: Page, server: RunningWorkspace) -> tuple[str, Locator]:
    """Open the checklist from the launcher and wait until its tour item shows not done, the window fitted to its
    list; the window's id and its tour item."""
    checklist_id = _open_the_checklist_from_the_launcher(page, server)
    tour_item = _page_of_window(page, checklist_id).locator('button[data-checklist-item="tour"]')
    expect(tour_item).to_have_attribute("data-done", "false", timeout=15000)
    _wait_for_checklist_fitted_to_its_list(page, checklist_id)
    return checklist_id, tour_item


def _run_the_tour_from_the_checklist_to_its_end(page: Page, checklist_id: str, tour_item: Locator) -> Locator:
    """Click the checklist's tour item and press Next to the tour's last card, then wait until the checklist is in
    front with its page loaded again and the tour item done; the tour's card."""
    checklist = _page_of_window(page, checklist_id)
    checklist.locator("html").evaluate("(root) => root.setAttribute('data-loaded-before-the-tour', '')")
    tour_item.click()
    card = page.locator("[data-tour-card]")
    expect(card).to_have_attribute("data-tour-card", "agent", timeout=10000)
    _press_next_through_the_tour(page, card, "done")
    _wait_for_window_in_front(page, checklist_id)
    # Each wait is shorter than the 10 s between the page's own reads, which would show the item done too.
    expect(checklist.locator("html[data-loaded-before-the-tour]")).to_have_count(0, timeout=5000)
    expect(tour_item).to_have_attribute("data-done", "true", timeout=5000)
    return card


# Whether the tour's box (a card of the tour's or a page's coach card) is drawn, has stopped sliding to where it
# belongs, and shows its words, which are away while its bubble travels from one card's place to the next.
_TOUR_BOX_IS_IN_PLACE_JS = """
() => {
  const box = document.querySelector('[data-tour-card], [data-tour-coach]');
  if (box === null || box.getAnimations().length !== 0) return false;
  const words = box.querySelector('[data-tour-words]');
  return words !== null && !words.inert && getComputedStyle(words).opacity === '1';
}
"""


def _wait_for_the_tour_box_in_place(page: Page) -> None:
    page.wait_for_function(_TOUR_BOX_IS_IN_PLACE_JS, timeout=5000)


def _assert_points_at_the_launcher_field(page: Page, box: Locator) -> None:
    """The tour's box stands above the launcher's field, its arrow on its bottom edge and over the field."""
    field = _box(page.locator("[data-launcher-field]"))
    arrow = _box(box.locator('[data-tour-arrow="above"]'))
    assert field["left"] < (arrow["left"] + arrow["right"]) / 2 < field["right"]
    assert _box(box)["bottom"] < field["top"]


def _gap_between(first: Locator, second: Locator) -> float:
    """How far apart the two elements' boxes are, zero when they touch or overlap."""
    a, b = _box(first), _box(second)
    across = max(a["left"] - b["right"], b["left"] - a["right"], 0.0)
    down = max(a["top"] - b["bottom"], b["top"] - a["bottom"], 0.0)
    return max(across, down)


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_tours_last_card_opens_the_onboarding_checklist_at_the_bottom_left_with_the_tour_checked(
    tmp_path: Path, page: Page
) -> None:
    """Next on the tour's last-but-one card shows the card that says to click the checklist's entries, and the
    checklist's window opens with it: at the desktop's bottom-left, fitted to its list, in front, the card above the
    launcher's field and pointing at it, clear of the taskbar, the tour item checked and crossed off, with every other
    window where and as large as it was, and nothing said about it in a notice. The cards about the agent's chat put
    its window on screen, in front, with the control they are about ringed, and no card moved a window. The
    workspace is a new one, where the tour reads finished only once its last card shows."""
    with _new_onboarding_workspace(tmp_path) as server:
        _size_the_page_for_the_tour(page)
        # A chat window of the user's own, so a window stands on the desktop as the checklist opens.
        _open_fixture_chat(page, server)
        card = _start_the_tour(page)
        boxes_at_the_start = page.evaluate(_WINDOW_BOXES_JS)
        assert len(boxes_at_the_start) == 1
        _press_next_through_the_tour(page, card, "providers")
        chat_id = _pinned_chat_window_id(server)
        _wait_for_window_in_front(page, chat_id)
        expect(page.locator('[data-tour-ring="model-picker"]')).to_be_visible(timeout=10000)
        _wait_for_the_tour_box_in_place(page)
        page.screenshot(path=str(tmp_path / "tour-card-about-the-chat.png"))
        _press_next_through_the_tour(page, card, "connect")
        expect(page.locator('[data-tour-ring="composer-plus"]')).to_be_visible(timeout=10000)
        _press_next_through_the_tour(page, card, "feedback")
        expect(page.locator("[data-tour-ring]")).to_have_count(0)
        boxes_before = page.evaluate(_WINDOW_BOXES_JS)
        assert set(boxes_before) == {*boxes_at_the_start, chat_id}
        for window_id, box in boxes_at_the_start.items():
            assert boxes_before[window_id] == pytest.approx(box, abs=0.5), f"{window_id} moved or changed size"
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []
        assert get_json(f"{server.shell_url}/api/tour")["is_finished"] is False
        _wait_for_the_tour_box_in_place(page)
        page.screenshot(path=str(tmp_path / "tour-last-but-one-card.png"))

        card.locator("[data-tour-next]").click()

        expect(card).to_have_attribute("data-tour-card", "done")
        expect(card.locator("p")).to_have_text(_TOUR_LAST_CARD_PARAGRAPHS)
        expect(card.locator("[data-tour-next]")).to_have_text("Done")
        # The last card has its one button alone, and the launcher's field it points at ringed.
        expect(card.locator("[data-tour-exit], [data-tour-count]")).to_have_count(0)
        expect(page.locator('[data-tour-ring="launcher"]')).to_be_visible()
        checklist_id = _checklist_window_id(server)
        checklist = _page_of_window(page, checklist_id)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)
        _wait_for_the_tour_box_in_place(page)
        _assert_points_at_the_launcher_field(page, card)
        assert _gap_between(card, page.locator("[data-taskbar]")) > 0
        tour_item = checklist.locator('[data-checklist-item="tour"]')
        expect(tour_item).to_have_attribute("data-done", "true")
        expect(tour_item.locator("[data-checklist-label]")).to_have_css("text-decoration-line", "line-through")
        expect(checklist.locator('[data-checklist-item][data-done="true"]')).to_have_count(1)
        boxes_after = page.evaluate(_WINDOW_BOXES_JS)
        assert set(boxes_after) == {*boxes_before, checklist_id}
        for window_id, box in boxes_before.items():
            assert boxes_after[window_id] == pytest.approx(box, abs=0.5), f"{window_id} moved or changed size"
        expect(page.locator("[data-toast]")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "tour-last-card.png"))


# Keeps, on each document's own window, the name of every CSS animation that started in it, in order.
_RECORD_STARTED_ANIMATIONS_JS = """
window.addEventListener('animationstart', (event) => {
  (window.startedAnimations ??= []).push(event.animationName);
});
"""
_STARTED_ANIMATIONS_JS = "() => window.startedAnimations ?? []"


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_onboarding_checklist_lists_the_five_items_and_checks_and_crosses_off_one_once_it_is_done(
    tmp_path: Path, page: Page
) -> None:
    """The checklist is an app with a shortcut on the desktop, which opens it in a window with the compact title bar
    fitted to its list. Its page lists the five onboarding items in order under no heading, none checked in a
    workspace where none is done; the one whose pointer needs the Imbue Studio chrome is a plain row here, where no
    chrome frames the workspace. An item that becomes done is checked and crossed off the next time the page
    reads, its check popping in unless the user asked for reduced motion."""
    with _new_onboarding_workspace(tmp_path) as server:
        page.add_init_script(_RECORD_STARTED_ANIMATIONS_JS)
        _land_on_the_desktop(page, server)
        shortcut = page.locator(f'[data-shortcut="{_CHECKLIST_APP_NAME}:open"]')
        # A shortcut runs only once the page has the app list; until then it draws as connecting.
        expect(shortcut).not_to_have_attribute("data-connecting", "true", timeout=15000)
        shortcut.dblclick()
        checklist_id = _checklist_window_id(server)
        checklist = _page_of_window(page, checklist_id)

        items = checklist.locator("[data-checklist-item]")
        expect(items).to_have_text(_CHECKLIST_LABELS, timeout=15000)
        expect(checklist.locator("h1, h2, h3")).to_have_count(0)
        # The page reports its title once the shell has greeted it.
        wait_until_true(
            lambda: _app_windows(server, _CHECKLIST_APP_NAME)[0]["title"] == "Onboarding checklist",
            15.0,
            "the checklist's page reporting its title to the shell",
        )
        _wait_for_checklist_fitted_to_its_list(page, checklist_id)
        for item_id in ("tour", "build_app", "connect_data", "phone_access", "new_chat"):
            expect(checklist.locator(f'[data-checklist-item="{item_id}"]')).to_have_attribute("data-done", "false")
        expect(checklist.locator("[data-checklist-check] svg")).to_have_count(0)
        assert checklist.locator("html").evaluate(_STARTED_ANIMATIONS_JS) == []
        expect(checklist.locator("button[data-checklist-item]")).to_have_text(
            [_CHECKLIST_LABELS[0], _CHECKLIST_LABELS[1], _CHECKLIST_LABELS[2], _CHECKLIST_LABELS[4]]
        )
        expect(checklist.locator("div[data-checklist-item]")).to_have_text([_CHECKLIST_LABELS[3]])
        page.locator(f'[data-window-id="{checklist_id}"]').screenshot(path=str(tmp_path / "checklist-none-done.png"))

        mark(Marker.SECOND_CHAT_STARTED)
        # Putting the window away and bringing it back has the page read again; its slow timer would too.
        _taskbar_entry(page, checklist_id).click()
        expect(page.locator(f'[data-window-id="{checklist_id}"]')).to_have_count(0)
        _taskbar_entry(page, checklist_id).click()

        new_chat = checklist.locator('[data-checklist-item="new_chat"]')
        expect(new_chat).to_have_attribute("data-done", "true", timeout=20000)
        expect(new_chat.locator("[data-checklist-check] svg")).to_have_count(1)
        pop = new_chat.locator(".checklist-check-pop")
        expect(pop).to_have_css("animation-name", "checklist-check-pop")
        wait_until_true(
            lambda: checklist.locator("html").evaluate(_STARTED_ANIMATIONS_JS) == ["checklist-check-pop"],
            5.0,
            "the check's pop playing, and nothing else moving",
        )
        expect(new_chat.locator("[data-checklist-label]")).to_have_css("text-decoration-line", "line-through")
        expect(checklist.locator('[data-checklist-item="build_app"] [data-checklist-label]')).to_have_css(
            "text-decoration-line", "none"
        )
        expect(checklist.locator('[data-checklist-item][data-done="true"]')).to_have_count(1)
        expect(items).to_have_text(_CHECKLIST_LABELS)
        page.locator(f'[data-window-id="{checklist_id}"]').screenshot(path=str(tmp_path / "checklist-one-done.png"))

        page.emulate_media(reduced_motion="reduce")
        expect(pop).to_have_css("animation-name", "none")


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_launcher_opens_the_onboarding_checklist_at_the_bottom_left(tmp_path: Path, page: Page) -> None:
    """The checklist's launcher row opens its window where its manifest says its windows first open: at the
    desktop's bottom-left, 260 pixels wide just above the taskbar, fitted to its list and in front, rather than at
    the cascade frame, with nothing said about it in a notice."""
    with _running_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)

        checklist_id = _open_the_checklist_from_the_launcher(page, server)

        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)
        expect(page.locator("[data-toast]")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "checklist-from-the-launcher.png"))


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklist_dragged_narrower_until_a_label_wraps_shows_its_whole_list_as_the_drag_ends(
    tmp_path: Path, page: Page
) -> None:
    """A window under a drag is drawn as the drag has it. A height the checklist's page says while the window's
    right edge is dragged in, as a label wraps onto a second line, is drawn once the drag ends, so the window still
    shows the whole list."""
    with _running_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        checklist_id = _open_the_checklist_from_the_launcher(page, server)
        listed = _page_of_window(page, checklist_id).locator("[data-checklist-content]")
        expect(_page_of_window(page, checklist_id).locator("[data-checklist-item]")).to_have_text(
            _CHECKLIST_LABELS, timeout=15000
        )
        _wait_for_checklist_fitted_to_its_list(page, checklist_id)
        list_before = _box(listed)

        edge = _box(page.locator(f'[data-window-id="{checklist_id}"] [data-resize-edge="e"]'))
        across, down = (edge["left"] + edge["right"]) / 2, (edge["top"] + edge["bottom"]) / 2
        page.mouse.move(across, down)
        page.mouse.down()
        for step in range(1, 13):
            page.mouse.move(across - step * 10, down)
        wait_until_true(
            lambda: (_box(listed)["bottom"] - _box(listed)["top"]) > (list_before["bottom"] - list_before["top"]) + 1,
            10.0,
            "a label wrapping as the window narrows",
        )
        page.mouse.up()

        _wait_for_checklist_fitted_to_its_list(page, checklist_id)
        page.screenshot(path=str(tmp_path / "checklist-narrowed.png"))


@pytest.mark.flaky
@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklists_build_an_app_entry_asks_the_main_chat_and_new_chat_points_once_the_tour_is_done(
    tmp_path: Path, page: Page
) -> None:
    """Once the tour's last card is done, a click on "Build an app" sends the main chat's agent the request for help
    building one, behind the block that asks for its scripted reply, with the chat's window in front and no card at
    the avatar; a second click sends it again. A click on "Work in parallel" then has
    the chat list point at its New chat button, with the chat's window in front again although the click raised the
    checklist's, and does so again once that mark is dismissed. The last card stands over the checklist, so its
    entries take a click once Done has put it away."""
    with _running_onboarding_workspace(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        _land_on_the_desktop(page, server)
        chat_id = _pinned_chat_window_id(server)
        card = _start_the_tour(page)
        _press_next_through_the_tour(page, card, "done")
        checklist_id = _checklist_window_id(server)
        _wait_for_window_at_the_bottom_left(page, checklist_id)
        _wait_for_window_in_front(page, checklist_id)
        wait_until_true(
            lambda: get_json(f"{server.shell_url}/api/tour")["is_finished"] is True, 10.0, "the tour being finished"
        )
        checklist = _page_of_window(page, checklist_id)
        build_app = checklist.locator('button[data-checklist-item="build_app"]')
        card.locator("[data-tour-next]").click()
        expect(card).to_have_count(0)

        build_app.click()

        wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)], timeout=15.0)
        _wait_for_window_in_front(page, chat_id)
        expect(page.locator("[data-tour-coach], [data-tour-ring]")).to_have_count(0)

        # The chat's window may stand over the checklist's: its bar entry brings the checklist back in front.
        _bring_window_in_front(page, checklist_id)
        build_app.click()
        wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)] * 2, timeout=15.0)
        _wait_for_window_in_front(page, chat_id)

        _bring_window_in_front(page, checklist_id)
        checklist.locator('button[data-checklist-item="new_chat"]').click()

        chat_root = _page_of_window(page, chat_id)
        mark_text = chat_root.locator(".coach-mark .coach-mark-text")
        expect(mark_text).to_have_text(_NEW_CHAT_COACH_TEXT, timeout=15000)
        expect(chat_root.locator(".chat-rail-new")).to_have_class(re.compile(r"\bcoach-pulse\b"))
        _wait_for_window_in_front(page, chat_id)
        expect(page.locator("[data-toast]")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "new-chat-pointer.png"))

        chat_root.locator(".coach-mark .coach-mark-dismiss").click()
        expect(mark_text).to_have_count(0)
        _bring_window_in_front(page, checklist_id)
        checklist.locator('button[data-checklist-item="new_chat"]').click()
        expect(mark_text).to_have_text(_NEW_CHAT_COACH_TEXT, timeout=15000)
        _wait_for_window_in_front(page, chat_id)


# Flaky: in CI the click has sent the main chat nothing within the wait, cause not found (MIND-1032).
@pytest.mark.flaky
@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklists_connect_your_data_entry_asks_the_main_chat_for_help_and_brings_it_to_the_front(
    tmp_path: Path, page: Page
) -> None:
    """A click on "Connect your data" sends the main chat's agent "Can you help me connect my data?" as the user's
    message, and the chat's window comes to the front showing the main chat, although the click raised the
    checklist's, with nothing said in a notice."""
    with _running_onboarding_workspace(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        # The fixture's chat is the workspace's only chat, so it is the main chat.
        assert server.chat_state.agent_manager.get_main_chat_id() == ChatId(FIXTURE_AGENT_ID)
        _land_on_the_desktop(page, server)
        chat_window_id = _pinned_chat_window_id(server)
        page.locator("[data-launcher-field] textarea").click()
        page.locator(f'[data-launcher-overlay] [data-launch="{_CHECKLIST_APP_NAME}:open"]').click()
        checklist_id = _checklist_window_id(server)
        checklist = _page_of_window(page, checklist_id)
        connect_data = checklist.locator('button[data-checklist-item="connect_data"]')
        expect(connect_data).to_have_text(_CHECKLIST_LABELS[2], timeout=15000)
        _wait_for_window_in_front(page, checklist_id)

        connect_data.click()

        wait_for(lambda: (FIXTURE_AGENT_ID, _CONNECT_DATA_REQUEST_TEXT) in messenger.sent, timeout=15.0)
        assert len(messenger.sent) == 1
        _wait_for_window_in_front(page, chat_window_id)
        expect(
            _page_of_window(page, chat_window_id).locator(f'iframe.chat-root-frame[data-chat-id="{FIXTURE_AGENT_ID}"]')
        ).to_be_visible(timeout=15000)
        expect(page.locator("[data-toast]")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "connect-data-request-sent.png"))


# Flaky: in CI the click has sent the main chat nothing within the wait, cause not found (MIND-1032).
@pytest.mark.flaky
@_needs_the_checklist_frontend
@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_the_checklists_build_an_app_entry_asks_the_main_chat_for_help_and_shows_only_the_request(
    tmp_path: Path, page: Page
) -> None:
    """A click on "Build an app" sends the main chat's agent "Can you help me build an app?" behind the block that asks
    for its scripted reply, and the chat's window comes to the front showing the main chat, with no card at the
    avatar and nothing said in a notice. Once the transcript records the message as delivered, the user's bubble
    shows the request's words alone."""
    with _running_onboarding_workspace(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        assert server.chat_state.agent_manager.get_main_chat_id() == ChatId(FIXTURE_AGENT_ID)
        _land_on_the_desktop(page, server)
        chat_window_id = _pinned_chat_window_id(server)
        checklist_id = _open_the_checklist_from_the_launcher(page, server)
        build_app = _page_of_window(page, checklist_id).locator('button[data-checklist-item="build_app"]')
        expect(build_app).to_have_text(_CHECKLIST_LABELS[1], timeout=15000)
        _wait_for_window_in_front(page, checklist_id)

        build_app.click()

        wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)], timeout=15.0)
        _wait_for_window_in_front(page, chat_window_id)
        chat = _page_of_window(page, chat_window_id).frame_locator(
            f'iframe.chat-root-frame[data-chat-id="{FIXTURE_AGENT_ID}"]'
        )
        _append_user_turn(server.session_file, "build-app-request", _BUILD_APP_DELIVERY)
        expect(chat.locator(".message-user-bubble .message-content").last).to_have_text(
            BUILD_APP_REQUEST_TEXT, timeout=15000
        )
        expect(page.locator("[data-tour-coach], [data-tour-ring]")).to_have_count(0)
        expect(page.locator("[data-toast]")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "build-app-request-sent.png"))


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklists_build_an_app_entry_asks_the_main_chat_from_a_phone(tmp_path: Path, page: Page) -> None:
    """In the phone layout, where the shell draws no coach card, a click on "Build an app" in the checklist the phone
    shows sends the main chat's agent the request, and the phone switches to the chat's window."""
    with _running_onboarding_workspace(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        assert page.context.browser is not None
        context = page.context.browser.new_context(**_MOBILE_CONTEXT_ARGS)
        try:
            phone = context.new_page()
            phone.goto(
                f"{server.shell_url}/?"
                + urllib.parse.urlencode({"open": f"{_CHECKLIST_APP_NAME}:/", _CHECKLIST_WAIT_QUERY_PARAM: 0})
            )
            expect(phone.locator("[data-phone-bar]")).to_be_visible(timeout=15000)
            checklist_id = _checklist_window_id(server)
            expect(phone.locator("[data-phone-pill]")).to_have_attribute(
                "data-phone-pill", checklist_id, timeout=15000
            )
            build_app = phone.frame_locator(f'iframe[data-live-page="{checklist_id}"]').locator(
                'button[data-checklist-item="build_app"]'
            )
            expect(build_app).to_have_text(_CHECKLIST_LABELS[1], timeout=15000)

            build_app.click()

            wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)], timeout=15.0)
            expect(phone.locator("[data-phone-pill]")).to_have_attribute(
                "data-phone-pill", _pinned_chat_window_id(server), timeout=15000
            )
            expect(phone.locator("[data-toast]")).to_have_count(0)
            phone.screenshot(path=str(tmp_path / "build-app-request-from-a-phone.png"))
        finally:
            context.close()


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklists_build_an_app_entry_asks_the_main_chat_from_a_pulled_out_window(
    tmp_path: Path, page: Page
) -> None:
    """In a pulled-out checklist window, whose own shell draws no coach card, a click on "Build an app" sends the main
    chat's agent the request."""
    with _running_onboarding_workspace(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        _land_on_the_desktop(page, server)
        checklist_id = _open_the_checklist_from_the_launcher(page, server)
        solo = page.context.new_page()
        try:
            solo.goto(
                f"{server.shell_url}/?"
                + urllib.parse.urlencode({"solo": checklist_id, _CHECKLIST_WAIT_QUERY_PARAM: 0})
            )
            build_app = solo.frame_locator(f'iframe[data-live-page="{checklist_id}"]').locator(
                'button[data-checklist-item="build_app"]'
            )
            expect(build_app).to_have_text(_CHECKLIST_LABELS[1], timeout=15000)

            build_app.click()

            wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)], timeout=15.0)
            expect(solo.locator("[data-toast]")).to_have_count(0)
        finally:
            solo.close()


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_leaving_the_tour_on_its_first_card_puts_it_away_and_opens_nothing(tmp_path: Path, page: Page) -> None:
    """Exit on the tour's first card puts the tour away and nothing comes up in its place: no card, no ring, no
    checklist and no notice. In the checklist, opened from the launcher, the new-chat entry then brings up the chat
    list, which nothing had shown yet, pointing at its New chat button; the checklist's taskbar entry brings it back,
    and its build-an-app entry sends the main chat's agent the request for help building one, with no card at the
    avatar."""
    with _running_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        card = _start_the_tour(page)
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []

        card.locator("[data-tour-exit]").click()

        expect(card).to_have_count(0)
        expect(page.locator("[data-tour-coach], [data-tour-ring]")).to_have_count(0)
        wait_until_true(
            lambda: get_json(f"{server.shell_url}/api/tour")["is_finished"] is True, 10.0, "the tour being finished"
        )
        page.wait_for_timeout(_HOLD_WATCH_MS)
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []
        expect(page.locator("[data-toast]")).to_have_count(0)
        page.screenshot(path=str(tmp_path / "tour-left-early.png"))

        checklist_id = _open_the_checklist_from_the_launcher(page, server)
        checklist = _page_of_window(page, checklist_id)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)

        chat_id = _pinned_chat_window_id(server)
        expect(page.locator(f'[data-window-id="{chat_id}"]')).to_have_count(0)
        checklist.locator('button[data-checklist-item="new_chat"]').click()

        chat_root = _page_of_window(page, chat_id)
        expect(chat_root.locator(".coach-mark .coach-mark-text")).to_have_text(_NEW_CHAT_COACH_TEXT, timeout=15000)
        _wait_for_window_in_front(page, chat_id)
        page.screenshot(path=str(tmp_path / "new-chat-pointer-from-a-hidden-chat.png"))

        # The chat's window came up over the checklist: its bar entry brings the checklist back.
        _bring_window_in_front(page, checklist_id)
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        checklist.locator('button[data-checklist-item="build_app"]').click()

        wait_for(lambda: messenger.sent == [(FIXTURE_AGENT_ID, _BUILD_APP_DELIVERY)], timeout=15.0)
        _wait_for_window_in_front(page, chat_id)
        expect(page.locator("[data-tour-coach], [data-tour-ring]")).to_have_count(0)
        expect(page.locator("[data-toast]")).to_have_count(0)


# Keeps, on the shell's own window, every word a page it frames has said of the first conversation, in order.
_RECORD_FIRST_CONVERSATION_STEPS_JS = """
window.addEventListener('message', (event) => {
  if (event.data?.type !== 'shell:first-conversation-step') return;
  (window.firstConversationSteps ??= []).push(event.data.isPending);
});
"""
_LAST_FIRST_CONVERSATION_STEP_JS = "() => (window.firstConversationSteps ?? []).slice(-1)[0]"
_FIRST_CONVERSATION_IS_PENDING_JS = "() => (window.firstConversationSteps ?? []).slice(-1)[0] === true"


def _land_mid_first_conversation(page: Page, server: RunningWorkspace) -> ChatId:
    """Land on the desktop of a workspace whose first-run chat still shows its welcome unanswered, and open the
    avatar's window: the first conversation is had there, and its page is the one that tells the shell where the
    conversation stands. Returns the chat's id once that page has said the conversation is under way."""
    manager = server.chat_state.agent_manager
    first_run_chat_id = ChatId(manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True).chat_id)
    page.add_init_script(_RECORD_FIRST_CONVERSATION_STEPS_JS)
    _land_on_the_desktop(page, server)
    _avatar_entry(page).click()
    page.wait_for_function(_FIRST_CONVERSATION_IS_PENDING_JS, timeout=15000)
    return first_run_chat_id


def _say_the_agents_are(server: RunningWorkspace, state: str) -> None:
    """Have the shell's avatar read the workspace's agents in ``state``, off the agent events it follows."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f000Z")
    lines = [
        {
            "timestamp": now,
            "type": "AGENT_STATE",
            "agent": {"id": "services", "state": state, "labels": {"is_primary": "true"}},
        },
        {"timestamp": now, "type": "AGENT_STATE", "agent": {"id": "worker", "state": state, "labels": {}}},
    ]
    with (server.state_dir / "agent-events.jsonl").open("a") as stream:
        stream.writelines(json.dumps(line) + "\n" for line in lines)


def _put_an_agent_to_work(server: RunningWorkspace) -> None:
    """Have the shell's avatar read an agent as running."""
    _say_the_agents_are(server, "RUNNING")


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_agents_first_work_opens_the_onboarding_checklist_at_the_bottom_left_and_no_tour(
    tmp_path: Path, page: Page
) -> None:
    """In a new workspace whose shell has no checklist wait, the first time an agent goes to work the checklist's
    window opens at the desktop's bottom-left, fitted to its list and in front, and no tour card shows. The
    workspace's record says the checklist was offered and no tour seen."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        assert get_json(f"{server.shell_url}/api/tour")["is_checklist_offered"] is False

        _put_an_agent_to_work(server)

        expect(_avatar_entry(page)).to_have_attribute("data-mood", "working", timeout=15000)
        # No chat window is on screen, so no page speaks of a first conversation and the shell waits out the time
        # it gives one to.
        checklist_id = _checklist_window_id(server, timeout_seconds=30.0)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)
        expect(page.locator("[data-tour-card]")).to_have_count(0)
        assert get_json(f"{server.shell_url}/api/tour") == {
            "is_seen": False,
            "resume_card_id": None,
            "is_finished": False,
            "is_checklist_offered": True,
        }
        page.screenshot(path=str(tmp_path / "checklist-on-the-agents-first-work.png"))


# What the avatar says as it visits the checklist the agent's work puts up (``CHECKLIST_VISIT_LINES``).
_CHECKLIST_VISIT_LINES = ["Here are a few tips on how to use Studio, while you wait!", "Enjoy!"]
# How far the visiting avatar's box hangs off the window's left edge (``AVATAR_VISIT_LEFT_OF_WINDOW_PX``) and stands
# above its top (``AVATAR_VISIT_ABOVE_WINDOW_PX``), the least gap between it and the backdrop's left edge
# (``AVATAR_VISIT_EDGE_GAP_PX``), the bubble's gap from its right (``AVATAR_SPEECH_GAP_PX``) and the tallest it is
# drawn, which the room check allows for (``AVATAR_SPEECH_MAX_HEIGHT_PX``), and the share of the backdrop's width a
# window opened in a corner is drawn in from its left (``OPEN_CORNER_INSET``).
_AVATAR_VISIT_LEFT_OF_WINDOW_PX = 20
_AVATAR_VISIT_ABOVE_WINDOW_PX = 61
_AVATAR_VISIT_EDGE_GAP_PX = 8
_AVATAR_SPEECH_GAP_PX = 9
_AVATAR_SPEECH_MAX_HEIGHT_PX = 64
_OPEN_CORNER_INSET = 0.02

# Watches the shell's desktop from before the agent works, for every window that was not drawn then: how its chrome
# and its page's box were first drawn, how it came on screen, and what the avatar did meanwhile. Every frame of the
# window's slide, a task posted from the frame samples where its content box and its page's box are and how opaque
# each is, after the frame's own work has run.
_WATCH_THE_VISIT_JS = """
(knownWindowIds) => {
  const known = new Set(knownWindowIds);
  const watch = {
    chromeFirst: null, pageFirst: null, arrivals: [], pageArrivals: [], isAvatarAwaySeen: false, lines: [], slide: [],
  };
  window.__visitWatch = watch;
  const newChrome = () =>
    [...document.querySelectorAll('[data-window-id][data-window-state]')].find(
      (chrome) => !known.has(chrome.getAttribute('data-window-id')));
  const pageBoxOf = (windowId) =>
    document.querySelector(`iframe[data-live-page="${windowId}"]`)?.parentElement ?? null;
  const note = (list, value) => { if (value !== null && !list.includes(value)) list.push(value); };
  const look = () => {
    const chrome = newChrome();
    if (chrome !== undefined) {
      const windowId = chrome.getAttribute('data-window-id');
      if (watch.chromeFirst === null) {
        watch.chromeFirst = {
          windowId, arrival: chrome.getAttribute('data-window-arrival'), opacity: getComputedStyle(chrome).opacity,
        };
      }
      note(watch.arrivals, chrome.getAttribute('data-window-arrival'));
      const pageBox = pageBoxOf(windowId);
      if (pageBox !== null) {
        note(watch.pageArrivals, pageBox.getAttribute('data-page-arrival'));
        if (watch.pageFirst === null && getComputedStyle(pageBox).visibility !== 'hidden') {
          watch.pageFirst = { arrival: pageBox.getAttribute('data-page-arrival'), opacity: getComputedStyle(pageBox).opacity };
        }
      }
    }
    if (document.querySelector('[data-avatar-away]') !== null) watch.isAvatarAwaySeen = true;
    const said = document.querySelector('[data-avatar-speech]')?.getAttribute('data-avatar-speech') ?? '';
    if (said !== '') note(watch.lines, said);
  };
  new MutationObserver(look).observe(document.body, { subtree: true, childList: true, attributes: true });
  let framesSinceSlide = null;
  const sampleSlide = () => {
    const chrome = newChrome();
    if (chrome === undefined) return;
    const isSliding = chrome.getAttribute('data-window-arrival') === 'sliding';
    if (isSliding) framesSinceSlide = 0;
    else if (framesSinceSlide !== null) framesSinceSlide += 1;
    if (framesSinceSlide === null || framesSinceSlide > 5) return;
    const content = chrome.querySelector('[data-window-content]').getBoundingClientRect();
    const pageBox = pageBoxOf(chrome.getAttribute('data-window-id'));
    const page = pageBox?.getBoundingClientRect() ?? null;
    watch.slide.push({
      isSliding,
      contentLeft: content.left, contentTop: content.top,
      pageLeft: page?.left ?? null, pageTop: page?.top ?? null,
      chromeOpacity: Number(getComputedStyle(chrome).opacity),
      pageOpacity: pageBox === null ? null : Number(getComputedStyle(pageBox).opacity),
    });
  };
  const channel = new MessageChannel();
  channel.port1.onmessage = sampleSlide;
  const everyFrame = () => { channel.port2.postMessage(null); requestAnimationFrame(everyFrame); };
  requestAnimationFrame(everyFrame);
}
"""


def _watch_the_visit(page: Page) -> None:
    """Watch from now for the checklist's window coming on screen and the avatar's visit (``_WATCH_THE_VISIT_JS``)."""
    known = page.evaluate(
        "() => [...document.querySelectorAll('[data-window-id][data-window-state]')].map((w) => w.getAttribute('data-window-id'))"
    )
    page.evaluate(_WATCH_THE_VISIT_JS, known)


def _visit_watched(page: Page) -> dict[str, Any]:
    return page.evaluate("() => window.__visitWatch")


def _wait_for_the_avatar_home(page: Page, home: dict[str, float]) -> None:
    """Wait until the avatar is back at ``home``, still, saying nothing."""
    expect(page.locator("[data-avatar-away]")).to_have_count(0, timeout=10000)
    expect(page.locator("[data-avatar-speech]")).to_have_count(0)
    page.wait_for_function(
        "() => document.querySelector('[data-floating-entries] [data-entry-style=\"avatar\"]').getAnimations().length === 0",
        timeout=5000,
    )
    back = _box(_avatar_entry(page))
    assert abs(back["left"] - home["left"]) <= 1 and abs(back["top"] - home["top"]) <= 1, (back, home)


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_avatar_visits_the_checklist_the_agents_first_work_puts_up_says_its_lines_and_goes_home(
    tmp_path: Path, page: Page
) -> None:
    """As the agent's first work puts the checklist up, its window is first drawn unseen; once its page has said its
    height it slides down into place, its page with it, as the avatar spins in over its top-left corner and says
    its two lines in turn beside it, then spins back home. The bubble is a polite live region holding nothing to
    focus."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        avatar = _avatar_entry(page)
        expect(avatar).to_be_visible(timeout=15000)
        home = _box(avatar)
        _watch_the_visit(page)

        _put_an_agent_to_work(server)

        checklist_id = _checklist_window_id(server, timeout_seconds=30.0)
        speech = page.locator("[data-avatar-speech]")
        expect(speech).to_have_attribute("data-avatar-speech", _CHECKLIST_VISIT_LINES[0], timeout=15000)
        expect(speech).to_have_attribute("role", "status")
        expect(speech).to_have_attribute("aria-live", "polite")
        assert speech.locator("a, button, input, select, textarea, [tabindex]").count() == 0
        page.screenshot(path=str(tmp_path / "avatar-visit-first-line.png"))
        # Over the window's top-left corner as the prototype puts it, 20 px off its left edge, the bubble at its right,
        # and wholly inside the backdrop, at least the edge gap in from its left.
        backdrop = _box(page.locator("[data-backdrop-area]"))
        window_box = _box(page.locator(f'[data-window-id="{checklist_id}"]'))
        visiting = _box(page.locator("[data-avatar-away]"))
        corner_left = backdrop["left"] + _OPEN_CORNER_INSET * (backdrop["right"] - backdrop["left"])
        assert abs(window_box["left"] - corner_left) <= 1, (window_box, backdrop)
        assert abs(visiting["left"] - (window_box["left"] - _AVATAR_VISIT_LEFT_OF_WINDOW_PX)) <= 1, (
            visiting,
            window_box,
        )
        assert visiting["left"] >= backdrop["left"] + _AVATAR_VISIT_EDGE_GAP_PX, (visiting, backdrop)
        assert visiting["right"] <= backdrop["right"] and backdrop["top"] <= visiting["top"], (visiting, backdrop)
        assert visiting["bottom"] <= backdrop["bottom"], (visiting, backdrop)
        assert abs(visiting["top"] - (window_box["top"] - _AVATAR_VISIT_ABOVE_WINDOW_PX)) <= 1, (visiting, window_box)
        bubble = _box(speech.locator("[data-avatar-speech-bubble]"))
        assert abs(bubble["left"] - (visiting["right"] + _AVATAR_SPEECH_GAP_PX)) <= 1, (bubble, visiting)
        assert 0 < bubble["bottom"] - bubble["top"] <= _AVATAR_SPEECH_MAX_HEIGHT_PX, bubble
        expect(speech).to_have_attribute("data-avatar-speech", _CHECKLIST_VISIT_LINES[1], timeout=5000)
        page.screenshot(path=str(tmp_path / "avatar-visit-second-line.png"))
        _wait_for_the_avatar_home(page, home)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)

        watched = _visit_watched(page)
        # The window's very first drawing is held unseen, its page's box with it, and then it slides.
        assert watched["chromeFirst"] == {"windowId": checklist_id, "arrival": "held", "opacity": "0"}, watched
        assert watched["pageFirst"] is not None and watched["pageFirst"]["opacity"] == "0", watched
        assert watched["arrivals"] == ["held", "sliding"], watched
        assert watched["pageArrivals"] == ["held", "sliding"], watched
        assert watched["lines"] == _CHECKLIST_VISIT_LINES, watched
        # The page's box keeps to the window's content box through the slide, frame by frame, as both fade in.
        sliding = [sample for sample in watched["slide"] if sample["isSliding"] and sample["pageTop"] is not None]
        assert len(sliding) >= 5, watched["slide"]
        deviation = max(
            max(abs(sample["pageTop"] - sample["contentTop"]), abs(sample["pageLeft"] - sample["contentLeft"]))
            for sample in sliding
        )
        assert deviation <= 1, watched["slide"]
        assert all(abs(sample["pageOpacity"] - sample["chromeOpacity"]) <= 0.05 for sample in sliding), watched[
            "slide"
        ]


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_where_less_motion_is_asked_for_the_checklist_comes_up_with_no_visit(tmp_path: Path, page: Page) -> None:
    """With reduced motion asked for, the checklist the agent's first work puts up is drawn straight away at the
    desktop's bottom-left, and the avatar stays home saying nothing."""
    with _new_onboarding_workspace(tmp_path) as server:
        page.emulate_media(reduced_motion="reduce")
        _land_on_the_desktop(page, server)
        expect(_avatar_entry(page)).to_be_visible(timeout=15000)
        home = _box(_avatar_entry(page))
        _watch_the_visit(page)

        _put_an_agent_to_work(server)

        checklist_id = _checklist_window_id(server, timeout_seconds=30.0)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)
        page.wait_for_timeout(1500)
        watched = _visit_watched(page)
        assert watched["chromeFirst"]["arrival"] is None, watched
        assert watched["arrivals"] == [] and watched["pageArrivals"] == [], watched
        assert watched["isAvatarAwaySeen"] is False and watched["lines"] == [], watched
        assert _box(_avatar_entry(page)) == home
        page.screenshot(path=str(tmp_path / "checklist-with-reduced-motion.png"))


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_a_click_on_the_checklists_title_bar_during_the_avatars_visit_sends_it_home_at_once(
    tmp_path: Path, page: Page
) -> None:
    """A press on a window's frame (here the checklist's title bar) while the avatar visits the checklist ends the
    visit there and then: the avatar back home, the bubble gone, and the checklist drawn as usual at the
    bottom-left."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        expect(_avatar_entry(page)).to_be_visible(timeout=15000)
        home = _box(_avatar_entry(page))

        _put_an_agent_to_work(server)

        checklist_id = _checklist_window_id(server, timeout_seconds=30.0)
        speech = page.locator("[data-avatar-speech]")
        expect(speech).to_have_attribute("data-avatar-speech", _CHECKLIST_VISIT_LINES[0], timeout=15000)
        page.locator(f'[data-window-id="{checklist_id}"] [data-drag-handle]').click()

        expect(page.locator("[data-avatar-away]")).to_have_count(0, timeout=1000)
        expect(speech).to_have_count(0)
        assert _box(_avatar_entry(page)) == home
        expect(page.locator("[data-window-arrival]")).to_have_count(0)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)


# The window whose page frame holds the shell document's focus, or null when no page's frame does.
_WINDOW_OF_THE_ACTIVE_FRAME_JS = "() => document.activeElement?.getAttribute('data-live-page') ?? null"


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklist_coming_up_by_itself_leaves_the_keyboard_in_the_chat_composer(
    tmp_path: Path, page: Page
) -> None:
    """Someone typing a follow-up in the chat as the checklist comes up by itself keeps typing into the composer:
    every key pressed before, while and after the checklist's window appears, and through the avatar's visit to it,
    lands there, with no click, and the checklist stands in front of the chat window it overlaps."""
    with _new_onboarding_workspace(tmp_path) as server:
        _size_the_page_for_the_tour(page)
        query = urllib.parse.urlencode(
            {"open": f"{CHAT_APP_NAME}:{_FIXTURE_ROOT_PATH}", _CHECKLIST_WAIT_QUERY_PARAM: "3000"}
        )
        _land(page, server, "?" + query)
        textbox = _chat(page).locator(".message-input-textbox")
        expect(textbox).to_be_editable(timeout=15000)
        textbox.fill("Build me a tracker")
        textbox.press("Enter")
        expect(textbox).to_have_value("")
        home = _box(_avatar_entry(page))
        _put_an_agent_to_work(server)
        textbox.click()
        _watch_the_visit(page)
        chat_frame = _chat_frame(page)

        def has_keyboard_in_composer() -> bool:
            # ``hasFocus``: the page holds the keyboard, which its own active element alone does not say.
            return bool(
                chat_frame.evaluate(
                    "() => document.hasFocus() && document.activeElement?.classList.contains('message-input-textbox')"
                )
            )

        assert has_keyboard_in_composer()
        chat_window_id = page.evaluate(_WINDOW_OF_THE_ACTIVE_FRAME_JS)
        assert chat_window_id is not None
        # Typed a key at a time, as a person types, until the shell has opened the checklist's window and on after.
        typed = ""
        while len(_app_windows(server, _CHECKLIST_APP_NAME)) == 0:
            assert len(typed) < 400, "the checklist never came up while typing"
            page.keyboard.type("a")
            typed += "a"
            page.wait_for_timeout(50)
        checklist_id = _checklist_window_id(server)
        for letter in " as it came up":
            page.keyboard.type(letter)
            typed += letter
            page.wait_for_timeout(50)
        _wait_for_the_checklist_at_the_bottom_left(page, checklist_id)
        page.keyboard.type(" and after")
        typed += " and after"

        expect(textbox).to_have_value(typed)
        assert has_keyboard_in_composer()
        assert page.evaluate(_WINDOW_OF_THE_ACTIVE_FRAME_JS) == chat_window_id
        chat_box = _box(page.locator(f'[data-window-id="{chat_window_id}"]'))
        checklist_box = _box(page.locator(f'[data-window-id="{checklist_id}"]'))
        assert chat_box["left"] < checklist_box["right"] and checklist_box["top"] < chat_box["bottom"]
        # In front still, with no click: the keyboard in the chat's page raised nothing back over it.
        page.wait_for_timeout(_HOLD_WATCH_MS)
        assert page.evaluate(_WINDOW_IS_IN_FRONT_JS, checklist_id) is True
        page.screenshot(path=str(tmp_path / "checklist-up-while-typing-in-the-chat.png"))
        # The avatar visited the checklist and said its lines meanwhile, and is home again with the keyboard untouched.
        _wait_for_the_avatar_home(page, home)
        page.keyboard.type(" once it was home")
        typed += " once it was home"
        expect(textbox).to_have_value(typed)
        assert has_keyboard_in_composer()
        watched = _visit_watched(page)
        assert watched["isAvatarAwaySeen"] is True and watched["lines"] == _CHECKLIST_VISIT_LINES, watched


@_needs_the_checklist_frontend
@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_the_checklists_tour_item_starts_the_tour_and_pops_its_check_as_the_tour_ends(
    tmp_path: Path, page: Page
) -> None:
    """A click on "Take a quick tour" starts the tour from its first card. As its last card shows, the checklist,
    still open where it was, is brought in front and its page loaded again, with the tour item crossed off and its
    check popping in; a click on it then runs the tour again."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        checklist_id, tour_item = _open_the_checklist_with_its_tour_item_not_done(page, server)
        checklist_box = page.locator(f'[data-window-id="{checklist_id}"]').bounding_box()

        card = _run_the_tour_from_the_checklist_to_its_end(page, checklist_id, tour_item)

        expect(tour_item.locator(".checklist-check-pop")).to_have_css("animation-name", "checklist-check-pop")
        expect(tour_item.locator("[data-checklist-label]")).to_have_css("text-decoration-line", "line-through")
        assert page.locator(f'[data-window-id="{checklist_id}"]').bounding_box() == pytest.approx(checklist_box, abs=1)
        assert len(_app_windows(server, _CHECKLIST_APP_NAME)) == 1
        page.screenshot(path=str(tmp_path / "tour-item-checked.png"))

        card.locator("[data-tour-next]").click()
        expect(card).to_have_count(0)
        tour_item.click()
        expect(card).to_have_attribute("data-tour-card", "agent", timeout=10000)


# How long the checklist is watched, once its page has loaded again, for a change of height that must not come: the
# page says its size in the frame its list is laid out in, and the desktop draws a size on its next redraw.
_REFIT_WATCH_MS = 1000


@pytest.mark.flaky
@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklist_keeps_a_height_dragged_to_as_the_tours_end_loads_its_page_again(
    tmp_path: Path, page: Page
) -> None:
    """A height the person drags the checklist to is theirs once the drag ends, and stays as the tour's end brings the
    checklist in front and loads its page again: the page says the same height at the same width, which is no change
    to its list."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        checklist_id, tour_item = _open_the_checklist_with_its_tour_item_not_done(page, server)
        window = page.locator(f'[data-window-id="{checklist_id}"]')
        fitted = _box(window)

        edge = _box(window.locator('[data-resize-edge="n"]'))
        across, top = (edge["left"] + edge["right"]) / 2, edge["top"] + 1
        page.mouse.move(across, top)
        page.mouse.down()
        for step in range(1, 9):
            page.mouse.move(across, top - step * 10)
        page.mouse.up()
        dragged = _box(window)
        assert dragged["bottom"] - dragged["top"] == pytest.approx(fitted["bottom"] - fitted["top"] + 80, abs=2)

        _run_the_tour_from_the_checklist_to_its_end(page, checklist_id, tour_item)
        page.wait_for_timeout(_REFIT_WATCH_MS)

        assert _box(window) == pytest.approx(dragged, abs=1)


# How long the shell is watched to bring nothing up by itself: what it held back would be on the workspace's record
# one request after the agent went to work, and on screen a second request later.
_HOLD_WATCH_MS = 1500

_NEW_WORKSPACE_TOUR_RECORD = {
    "is_seen": False,
    "resume_card_id": None,
    "is_finished": False,
    "is_checklist_offered": False,
}


# Flaky: in CI the shell has brought nothing up by itself as the first-run tree ended, cause not found (MIND-835).
@pytest.mark.flaky
@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_checklist_waits_for_the_first_conversation_to_leave_its_tree_and_opens_as_it_does(
    tmp_path: Path, page: Page
) -> None:
    """In a new workspace whose first-run chat is still following its tree, an agent going to work opens nothing:
    the chat root told the shell the conversation is under way. The message that ends the tree, the pick "See what
    others have made", reaches the shell through the chat list's push, and the checklist's window opens while that
    same stretch of work goes on, with no tour card."""
    with _new_onboarding_workspace(tmp_path) as server:
        first_run_chat_id = _land_mid_first_conversation(page, server)
        avatar = _avatar_entry(page)
        expect(_page_of_window(page, _pinned_chat_window_id(server)).locator(".chat-rail-new").first).to_be_visible(
            timeout=15000
        )

        _put_an_agent_to_work(server)

        expect(avatar).to_have_attribute("data-mood", "working", timeout=15000)
        page.wait_for_timeout(_HOLD_WATCH_MS)
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []
        expect(page.locator("[data-tour-card]")).to_have_count(0)
        assert get_json(f"{server.shell_url}/api/tour") == _NEW_WORKSPACE_TOUR_RECORD
        page.screenshot(path=str(tmp_path / "checklist-held-by-the-first-conversation.png"))

        server.chat_state.agent_manager.advance_first_run_tree(first_run_chat_id, START_SHOWCASE_LABEL)

        checklist_id = _checklist_window_id(server)
        _wait_for_window_at_the_bottom_left(page, checklist_id)
        expect(avatar).to_have_attribute("data-mood", "working")
        expect(page.locator("[data-tour-card]")).to_have_count(0)
        assert page.evaluate(_LAST_FIRST_CONVERSATION_STEP_JS) is False
        page.screenshot(path=str(tmp_path / "checklist-opened-as-the-first-conversation-ended.png"))


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_a_shell_loaded_again_in_the_middle_of_the_first_conversation_opens_no_checklist(
    tmp_path: Path, page: Page
) -> None:
    """A shell that loads while an agent works hears of that work before its chat page has said anything of the
    first conversation. It brings nothing up until the page has spoken, so loading the shell again in the middle of
    that conversation opens no checklist and leaves the workspace's one offer of it unspent."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_mid_first_conversation(page, server)
        avatar = _avatar_entry(page)
        _put_an_agent_to_work(server)
        expect(avatar).to_have_attribute("data-mood", "working", timeout=15000)

        page.reload()

        expect(avatar).to_have_attribute("data-mood", "working", timeout=15000)
        page.wait_for_function(_FIRST_CONVERSATION_IS_PENDING_JS, timeout=15000)
        page.wait_for_timeout(_HOLD_WATCH_MS)
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []
        expect(page.locator("[data-tour-card]")).to_have_count(0)
        assert get_json(f"{server.shell_url}/api/tour") == _NEW_WORKSPACE_TOUR_RECORD
        page.screenshot(path=str(tmp_path / "checklist-held-across-a-reload.png"))


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_a_first_conversation_an_older_build_ended_asking_for_the_tour_starts_the_tour_instead_of_the_checklist(
    tmp_path: Path, page: Page
) -> None:
    """An older build ended the first conversation asking for the tour as it took "See what Studio can do": the
    agent's work on it starts the tour's first card and opens no checklist. Exit puts the tour away and opens none
    either; the checklist comes with the agent's next stretch of work, as it would have had no tour been asked for (at
    once here, where the shell's checklist wait is none)."""
    with _new_onboarding_workspace(tmp_path) as server:
        manager = server.chat_state.agent_manager
        first_run_chat_id = ChatId(manager.seed_chat("Main", FIRST_RUN_WELCOME, is_first_run=True).chat_id)
        write_first_run_tree(manager.chat_files_root / first_run_chat_id, FirstRunTreeStep.DONE, is_tour_asked=True)
        page.add_init_script(_RECORD_FIRST_CONVERSATION_STEPS_JS)
        _land_on_the_desktop(page, server)
        _avatar_entry(page).click()
        page.wait_for_function(f"() => ({_LAST_FIRST_CONVERSATION_STEP_JS})() === false", timeout=15000)

        _put_an_agent_to_work(server)

        card = page.locator("[data-tour-card]")
        expect(card).to_have_attribute("data-tour-card", "agent", timeout=15000)
        wait_until_true(
            lambda: get_json(f"{server.shell_url}/api/tour")["is_seen"] is True,
            10.0,
            "the tour being recorded as seen",
        )
        page.wait_for_timeout(_HOLD_WATCH_MS)
        assert get_json(f"{server.shell_url}/api/tour") == {**_NEW_WORKSPACE_TOUR_RECORD, "is_seen": True}
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []
        page.screenshot(path=str(tmp_path / "tour-started-by-the-first-conversation.png"))

        card.locator("[data-tour-exit]").click()

        expect(card).to_have_count(0)
        wait_until_true(
            lambda: get_json(f"{server.shell_url}/api/tour")["is_finished"] is True, 10.0, "the tour being finished"
        )
        page.wait_for_timeout(_HOLD_WATCH_MS)
        assert get_json(f"{server.shell_url}/api/tour") == {
            **_NEW_WORKSPACE_TOUR_RECORD,
            "is_seen": True,
            "is_finished": True,
        }
        assert _app_windows(server, _CHECKLIST_APP_NAME) == []

        _say_the_agents_are(server, "WAITING")
        expect(_avatar_entry(page)).to_have_attribute("data-mood", "idle", timeout=15000)
        _put_an_agent_to_work(server)

        checklist_id = _checklist_window_id(server)
        _wait_for_window_at_the_bottom_left(page, checklist_id)
        assert get_json(f"{server.shell_url}/api/tour")["is_checklist_offered"] is True


# what a person's use of the onboarding surfaces writes to the shell's client-activity log, from the click on the real
# page to the line in the file

_TOUR_EVENT_TYPES = ("tour_started", "tour_card_shown", "tour_paused", "tour_ended")
_TOUR_CARD_COUNT = len(_TOUR_CARD_IDS_BEFORE_THE_LAST) + 1
_GETTING_STARTED_APP_NAME = "getting-started"
_CATALOG_URL = "https://catalog.test/catalog.json"
_CATALOG_TEMPLATE_SLUG = "pantry"
# A published app of Showcase's own list (``showcaseApps.ts``).
_SHOWCASE_APP_SLUG = "laurens-todos"


def _logged_activity(server: RunningWorkspace, *event_types: str) -> list[dict[str, Any]]:
    """The events of ``event_types`` in the shell's client-activity log, oldest first."""
    log_path = server.state_dir / CLIENT_ACTIVITY_EVENTS_PATH
    if not log_path.is_file():
        return []
    events = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [event for event in events if event["type"] in event_types]


def _wait_for_logged_activity(server: RunningWorkspace, event_type: str, count: int = 1) -> list[dict[str, Any]]:
    """Wait until the log holds ``count`` events of ``event_type``; those events. A page's report is a request it
    does not wait on, so the line lands a moment after the click."""
    wait_until_true(
        lambda: len(_logged_activity(server, event_type)) >= count,
        15.0,
        f"{count} {event_type} event(s) reaching the client-activity log",
    )
    return _logged_activity(server, event_type)


def _without_the_envelope(event: Mapping[str, Any]) -> dict[str, Any]:
    """The event without what differs from run to run: its id and its timestamp."""
    return {name: value for name, value in event.items() if name not in ("event_id", "timestamp")}


def _tour_card_shown(client_id: str, card_index: int) -> dict[str, Any]:
    """The ``tour_card_shown`` event of the card at ``card_index`` among the tour's cards."""
    return {
        "type": "tour_card_shown",
        "source": "client_activity",
        "client_id": client_id,
        "card_id": [*_TOUR_CARD_IDS_BEFORE_THE_LAST, "done"][card_index],
        "card_index": card_index,
        "card_count": _TOUR_CARD_COUNT,
    }


def _assert_the_tour_run_is_logged(
    server: RunningWorkspace, client_id: str, trigger: str, last_card_index: int, outcome: str | None
) -> None:
    """The log holds one run of the tour and nothing else of the tour: its start by ``trigger`` on the first card,
    each card up to ``last_card_index`` in the order shown, and, for a run that ended, its end with ``outcome`` on
    that card as the last of them. The start and the first card are reported in the same moment, so the log may
    hold them in either order."""
    events = [_without_the_envelope(event) for event in _logged_activity(server, *_TOUR_EVENT_TYPES)]
    assert [event for event in events if event["type"] == "tour_started"] == [
        {
            "type": "tour_started",
            "source": "client_activity",
            "client_id": client_id,
            "trigger": trigger,
            "card_id": _TOUR_CARD_IDS_BEFORE_THE_LAST[0],
        }
    ]
    assert [event for event in events if event["type"] == "tour_card_shown"] == [
        _tour_card_shown(client_id, card_index) for card_index in range(last_card_index + 1)
    ]
    ended = [event for event in events if event["type"] == "tour_ended"]
    if outcome is None:
        assert ended == []
    else:
        assert ended == [{**_tour_card_shown(client_id, last_card_index), "type": "tour_ended", "outcome": outcome}]
        assert events[-1] == ended[0]
    assert [event for event in events if event["type"] == "tour_paused"] == []


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_a_tour_run_from_the_launcher_and_left_early_is_logged_card_by_card_with_its_exit(
    tmp_path: Path, page: Page
) -> None:
    """ "Show me around" in the launcher, Next and Exit write the run to the shell's client-activity log: its start
    from the launcher on the first card, each of the two cards shown with its place among the tour's, and its end
    as exited on the card that was up."""
    with _running_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        client_id = _client_id(page)
        card = _start_the_tour(page)
        _press_next_through_the_tour(page, card, "workspace")
        _wait_for_the_tour_box_in_place(page)
        _wait_for_logged_activity(server, "tour_card_shown", count=2)
        _assert_the_tour_run_is_logged(server, client_id, "launcher", last_card_index=1, outcome=None)

        card.locator("[data-tour-exit]").click()

        # Exit puts the tour away and leaves nothing behind.
        expect(card).to_have_count(0)
        _wait_for_logged_activity(server, "tour_ended")
        _assert_the_tour_run_is_logged(server, client_id, "launcher", last_card_index=1, outcome="exited")


# Flaky: the tour's ring around the model picker has not appeared within ten seconds, cause not found.
@_needs_the_checklist_frontend
@pytest.mark.flaky
@pytest.mark.timeout(120, func_only=False)
def test_a_tour_run_from_the_launcher_to_its_end_is_logged_card_by_card_as_completed(
    tmp_path: Path, page: Page
) -> None:
    """ "Show me around" in the launcher, Next on every card and Done on the last write the run to the shell's
    client-activity log: its start from the launcher, every card of the tour in order, and its end as completed on
    the last card, written by Done and not by the last card showing."""
    with _running_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        client_id = _client_id(page)
        card = _start_the_tour(page)
        _press_next_through_the_tour(page, card, "done")
        last_card_index = _TOUR_CARD_COUNT - 1
        _wait_for_logged_activity(server, "tour_card_shown", count=_TOUR_CARD_COUNT)
        _assert_the_tour_run_is_logged(server, client_id, "launcher", last_card_index, outcome=None)
        _wait_for_the_tour_box_in_place(page)

        card.locator("[data-tour-next]").click()

        expect(card).to_have_count(0)
        _wait_for_logged_activity(server, "tour_ended")
        _assert_the_tour_run_is_logged(server, client_id, "launcher", last_card_index, outcome="completed")


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_a_click_on_the_checklists_tour_entry_is_logged_and_so_is_the_tour_it_starts(
    tmp_path: Path, page: Page
) -> None:
    """A click on the checklist's "Take a quick tour", not yet done, writes a ``checklist_item_clicked`` naming the
    entry, that it was not done and the checklist's app, and the tour the click starts is logged as started by the
    checklist."""
    with _new_onboarding_workspace(tmp_path) as server:
        _land_on_the_desktop(page, server)
        client_id = _client_id(page)
        _checklist_id, tour_item = _open_the_checklist_with_its_tour_item_not_done(page, server)
        assert _logged_activity(server, "checklist_item_clicked", *_TOUR_EVENT_TYPES) == []

        tour_item.click()

        expect(page.locator("[data-tour-card]")).to_have_attribute("data-tour-card", "agent", timeout=10000)
        clicked = _wait_for_logged_activity(server, "checklist_item_clicked")
        assert [_without_the_envelope(event) for event in clicked] == [
            {
                "type": "checklist_item_clicked",
                "source": "client_activity",
                "client_id": client_id,
                "app": _CHECKLIST_APP_NAME,
                "item_id": "tour",
                "is_done": False,
            }
        ]
        _wait_for_logged_activity(server, "tour_started")
        _wait_for_logged_activity(server, "tour_card_shown")
        _assert_the_tour_run_is_logged(server, client_id, "checklist", last_card_index=0, outcome=None)


@_needs_the_checklist_frontend
@pytest.mark.timeout(120, func_only=False)
def test_the_owners_first_load_and_an_item_becoming_done_are_each_logged_once_by_the_shell(
    tmp_path: Path, page: Page
) -> None:
    """A workspace nobody has opened has logged no arrival. The owner's page loading writes an ``owner_arrived``
    naming its client, and the window it then opens is logged as the owner's. An onboarding item whose marker is
    set while the checklist is open is written as a ``checklist_item_done`` by the shell, at once and once, and the
    checklist shows it done when it next reads; loading the page again writes neither event again."""
    with _new_onboarding_workspace(tmp_path) as server:
        assert _logged_activity(server, "owner_arrived", "checklist_item_done", "window_opened") == []

        _land_on_the_desktop(page, server)
        client_id = _client_id(page)
        owner_arrived = {"type": "owner_arrived", "source": "client_activity", "client_id": client_id}
        arrived = _wait_for_logged_activity(server, "owner_arrived")
        assert [_without_the_envelope(event) for event in arrived] == [owner_arrived]
        checklist_id, _tour_item = _open_the_checklist_with_its_tour_item_not_done(page, server)
        opened = [
            event for event in _wait_for_logged_activity(server, "window_opened") if event["window_id"] == checklist_id
        ]
        assert [(event["client_id"], event["app"], event["is_owner"]) for event in opened] == [
            (client_id, _CHECKLIST_APP_NAME, True)
        ]
        assert _logged_activity(server, "checklist_item_done") == []

        mark(Marker.SECOND_CHAT_STARTED)

        new_chat_done = {
            "type": "checklist_item_done",
            "source": "client_activity",
            "client_id": "",
            "app": _CHECKLIST_APP_NAME,
            "item_id": "new_chat",
        }
        done = _wait_for_logged_activity(server, "checklist_item_done")
        assert [_without_the_envelope(event) for event in done] == [new_chat_done]
        # Putting the window away and bringing it back has the page read again; its slow timer would too.
        _taskbar_entry(page, checklist_id).click()
        expect(page.locator(f'[data-window-id="{checklist_id}"]')).to_have_count(0)
        _taskbar_entry(page, checklist_id).click()
        checklist = _page_of_window(page, checklist_id)
        expect(checklist.locator('[data-checklist-item="new_chat"]')).to_have_attribute(
            "data-done", "true", timeout=20000
        )

        _land_on_the_desktop(page, server)

        expect(_page_of_window(page, checklist_id).locator('[data-checklist-item="new_chat"]')).to_have_attribute(
            "data-done", "true", timeout=20000
        )
        logged = _logged_activity(server, "owner_arrived", "checklist_item_done")
        assert [_without_the_envelope(event) for event in logged] == [owner_arrived, new_chat_done]


@pytest.mark.parametrize(("pill_index", "suggestion_id"), [(1, "start-showcase"), (2, "start-learn")])
@pytest.mark.timeout(120, func_only=False)
def test_a_click_on_a_suggestion_of_the_first_conversation_is_logged_by_its_id_as_the_owners(
    tmp_path: Path, page: Page, pill_index: int, suggestion_id: str
) -> None:
    """A click on one of the welcome's start suggestions in a new workspace's first chat writes a
    ``first_chat_suggestion_clicked`` naming the client it came from, the suggestion by its id (never its words), and
    that the owner picked it; the chat's first conversation ends at the pick, without asking for the tour."""
    # Under reduced motion the welcome is drawn whole at once, with its suggestions open.
    page.emulate_media(reduced_motion="reduce")
    with running_workspace(tmp_path) as server:
        main_chat_id = _open_first_run_chat_past_the_provider_page(page, server)
        client_id = _client_id(page)
        pills = _chat(page, main_chat_id).locator(".suggestion-layer .suggestion-pill")
        expect(pills).to_have_text(_START_LABELS, timeout=15000)
        assert _logged_activity(server, "first_chat_suggestion_clicked") == []
        page.screenshot(path=str(tmp_path / "welcome-start-suggestions.png"))

        pills.nth(pill_index).click()

        clicked = _wait_for_logged_activity(server, "first_chat_suggestion_clicked")
        assert [_without_the_envelope(event) for event in clicked] == [
            {
                "type": "first_chat_suggestion_clicked",
                "source": "client_activity",
                "client_id": client_id,
                "suggestion_id": suggestion_id,
                "is_owner": True,
            }
        ]
        manager = server.chat_state.agent_manager
        assert manager.get_first_run_tree_step(ChatId(main_chat_id)) is FirstRunTreeStep.DONE
        assert manager.get_first_conversation_state() == FirstConversationState(is_pending=False, is_tour_asked=False)


@contextmanager
def _running_workspace_with_getting_started(tmp_path: Path) -> Generator[RunningWorkspace, None, None]:
    """The shell and the chat with the Getting Started app served beside them, over a catalog of one template. Its
    row leaves out the manifest's ``stop_when_no_windows``: no supervisor runs the app here."""
    manifest = load_manifest(_TEMPLATE_ROOT / "system/apps/getting_started/app.toml")
    catalog = build_template_catalog_store(
        catalog_url=_CATALOG_URL,
        state_directory=tmp_path / "getting-started-state",
        fetcher=FakeTemplateCatalogFetcher(
            body_by_url={_CATALOG_URL: catalog_document(catalog_template_document(_CATALOG_TEMPLATE_SLUG))}
        ),
    )
    getting_started = build_getting_started_app(
        GETTING_STARTED_STATIC_DIRECTORY, catalog, SHELL_STATIC_DIRECTORY / "_static" / "app_contract.js"
    )
    with serve_app(getting_started) as served:
        row = registry_row_toml(
            str(manifest.name),
            served.http_url,
            is_system=manifest.system,
            display_name=str(manifest.display_name),
            default_shortcuts=[("open", "focus")],
        )
        with running_workspace(tmp_path, extra_rows=(row,)) as server:
            yield server


def _getting_started_action(client_id: str, action_kind: str, action_key: str) -> dict[str, Any]:
    return {
        "type": "getting_started_action",
        "source": "client_activity",
        "client_id": client_id,
        "app": _GETTING_STARTED_APP_NAME,
        "action_kind": action_kind,
        "action_key": action_key,
    }


@pytest.mark.skipif(
    not (GETTING_STARTED_STATIC_DIRECTORY / "index.html").is_file(),
    reason="The Getting Started frontend is not built (run `npm run build` in system/); skipping e2e.",
)
@pytest.mark.timeout(120, func_only=False)
def test_a_showcase_card_opened_and_its_app_added_are_logged_by_the_apps_slug(tmp_path: Path, page: Page) -> None:
    """Opening a card's pop-over on the Getting Started page writes a ``getting_started_action`` naming the page's app
    and the Showcase app by its slug; its "Add to my workspace" writes a second one, and starts the adopting chat."""
    with _running_workspace_with_getting_started(tmp_path) as server:
        messenger = server.chat_state.agent_manager._messenger
        assert isinstance(messenger, RecordingMngrMessenger)
        # The page's media and the catalog live on origins that do not exist here.
        page.route("https://onboarding-media.imbueminds.com/**", lambda route: route.abort())
        page.route("https://catalog.test/**", lambda route: route.abort())
        _land(page, server)
        client_id = _client_id(page)
        page.locator("[data-launcher-field] textarea").click()
        page.locator(f'[data-launcher-overlay] [data-launch="{_GETTING_STARTED_APP_NAME}:open"]').click()
        wait_until_true(
            lambda: len(_app_windows(server, _GETTING_STARTED_APP_NAME)) == 1,
            15.0,
            "the Getting Started window opening",
        )
        window_id = str(_app_windows(server, _GETTING_STARTED_APP_NAME)[0]["id"])
        getting_started = _page_of_window(page, window_id)
        card = getting_started.locator(f'[data-showcase="featured"] [data-app="{_SHOWCASE_APP_SLUG}"]')
        expect(card).to_be_visible(timeout=15000)
        assert _logged_activity(server, "getting_started_action") == []

        card.click()

        popover = getting_started.locator(f'.modal-card[data-app="{_SHOWCASE_APP_SLUG}"]')
        expect(popover).to_be_visible()
        logged = _wait_for_logged_activity(server, "getting_started_action")
        template_opened = _getting_started_action(client_id, "template_opened", _SHOWCASE_APP_SLUG)
        assert [_without_the_envelope(event) for event in logged] == [template_opened]

        popover.locator(".new-tab-template-adopt").click()

        logged = _wait_for_logged_activity(server, "getting_started_action", count=2)
        assert [_without_the_envelope(event) for event in logged] == [
            template_opened,
            _getting_started_action(client_id, "template_adopted", _SHOWCASE_APP_SLUG),
        ]
        # The action starts a chat with its message through the launcher, which here sends it to the main chat.
        wait_for(lambda: len(messenger.sent) == 1, timeout=15.0, error_message="the action's message was never sent")


@pytest.mark.timeout(60, func_only=False)
def test_closing_a_window_by_its_close_control_is_logged_with_the_client_that_closed_it(
    e2e_server: RunningWorkspace, page: Page
) -> None:
    """The close control of a window's title bar writes a ``window_closed`` naming the window, its app, its desktop
    and the client whose person closed it, the owner's, with no requester: no op asked for it."""
    _open_fixture_chat_root(page, e2e_server)
    client_id = _client_id(page)
    window_id = str(_the_chat_window(e2e_server)["id"])
    assert _logged_activity(e2e_server, "window_closed") == []

    page.locator(f'[data-window-id="{window_id}"] [data-window-control="close"]').click()

    expect(page.locator(f'[data-window-id="{window_id}"]')).to_have_count(0, timeout=15000)
    closed = _wait_for_logged_activity(e2e_server, "window_closed")
    assert [_without_the_envelope(event) for event in closed] == [
        {
            "type": "window_closed",
            "source": "client_activity",
            "client_id": client_id,
            "desktop_id": _HOME_DESKTOP_ID,
            "app": str(CHAT_APP_NAME),
            "window_id": window_id,
            "requester": "",
            "is_owner": True,
        }
    ]


@pytest.mark.timeout(120, func_only=False)
def test_the_first_run_provider_page_shown_and_skipped_is_logged_with_no_account_connected(
    tmp_path: Path, page: Page
) -> None:
    """In a new workspace with no provider signed in, the provider page the shell frames over the desktop writes a
    ``provider_step_shown`` as it comes up, and Skip writes a ``provider_step_done`` as skipped, each naming the
    client the page was framed for and that no account was connected."""
    with running_workspace(tmp_path, is_account_signed_in=False, is_chat_pinned=True) as server:
        server.chat_state.agent_manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)
        _land(page, server)
        client_id = _client_id(page)
        # Entering the workspace, the Imbue Studio app asks for the chat list, whose page tells the shell the
        # provider page is owed.
        _post_chat_json(server, "/api/focus-chat", {"type": "minds:focus-chat", "client_id": client_id})
        cover = page.locator("#first-run-cover")
        skip = cover.content_frame.locator("#first-run-skip")
        expect(skip).to_be_visible(timeout=30000)
        shown = _wait_for_logged_activity(server, "provider_step_shown")
        assert _logged_activity(server, "provider_step_done") == []

        skip.click()

        expect(cover).to_have_count(0, timeout=15000)
        done = _wait_for_logged_activity(server, "provider_step_done")
        assert [_without_the_envelope(event) for event in [*shown, *done]] == [
            {
                "type": "provider_step_shown",
                "source": "client_activity",
                "client_id": client_id,
                "connected_account_count": 0,
            },
            {
                "type": "provider_step_done",
                "source": "client_activity",
                "client_id": client_id,
                "outcome": "skipped",
                "connected_account_count": 0,
            },
        ]
        assert len(_logged_activity(server, "provider_step_shown")) == 1


@pytest.mark.timeout(120, func_only=False)
def test_a_chat_whose_session_file_claude_deleted_says_so_instead_of_opening_blank(tmp_path: Path, page: Page) -> None:
    """Claude deletes a session file left unwritten past its retention period, while mngr's raw copy keeps
    every line of it. The chat cannot show those messages, but it must not open as an unexplained blank
    page: it says the messages are gone and how to get them back."""
    with _running_e2e_server(tmp_path) as server:
        raw_copy = server.agent_info.agent_state_dir / "logs" / "claude_transcript" / "events.jsonl"
        raw_copy.parent.mkdir(parents=True, exist_ok=True)
        raw_copy.write_text(
            "".join(
                json.dumps({**json.loads(line), "sessionId": FIXTURE_SESSION_ID}) + "\n"
                for line in server.session_file.read_text().splitlines()
            )
        )
        server.session_file.unlink()

        _open_fixture_chat_root(page, server)

        notice = _chat(page).locator(".message-list-history-missing")
        expect(notice).to_have_count(1, timeout=15000)
        expect(notice).to_contain_text("no longer available")
        expect(notice).to_contain_text("Ask an agent in another chat to restore them.")


def _start_digest_recurrence(server: RunningWorkspace) -> RecurrenceStarted:
    """One call of the morning digest's routine for its recurring chat, under a request id of its own."""
    answer = server.chat_state.agent_manager.new_recurrence(
        RecurringChatKey("routine:morning-digest"),
        RecurrenceCall(
            recipe=RecurrenceRecipe(
                title="Morning digest", template=CreateTemplate.AUTOMATION, labels={"routine": "morning-digest"}
            ),
            opening_message="Write today's digest",
            request_id=uuid4().hex,
            interrupt=False,
            account=None,
        ),
    )
    assert isinstance(answer, RecurrenceStarted), answer
    return answer


@pytest.mark.timeout(120, func_only=False)
def test_a_recurrence_that_lands_while_its_chat_is_open_draws_its_divider_at_once_and_after_a_reload(
    tmp_path: Path, page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page of a key's first chat draws no divider; when the key's second call lands, the divider numbered 2
    appears without a reload, and a reload draws it again from the read. Each agent takes its opening message into a
    Claude session, as a recurrence needs."""
    monkeypatch.setenv(FAKE_MNGR_CLAUDE_CONFIG_DIR_ENV, str(tmp_path / "created_claude_config"))
    with _running_e2e_server(tmp_path, messenger=SessionWritingMngrMessenger()) as server:
        chat_id = _start_digest_recurrence(server).chat_id
        _land(page, server, "?" + urllib.parse.urlencode({"open": f"{CHAT_APP_NAME}:{chat_root_path(chat_id)}"}))
        chat = _chat(page, chat_id)
        expect(chat.locator(".message-input-textbox")).to_be_visible(timeout=15000)
        expect(chat.locator(".recurrence-divider")).to_have_count(0)

        assert _start_digest_recurrence(server).answer.recurrence == 2
        expect(chat.locator(".recurrence-divider__title")).to_have_text("Recurrence 2", timeout=15000)

        page.reload()
        expect(_chat(page, chat_id).locator(".recurrence-divider__title")).to_have_text("Recurrence 2", timeout=15000)
