"""End-to-end tests for a chat panel opened during agent creation.

``POST /api/chats/create`` returns 201 as soon as the background ``mngr create`` thread
starts, but the agent is only registered with the ``AgentManager`` when that
thread finishes. Every endpoint the freshly opened panel calls resolves the
agent through that registry, so the panel's first ``/events`` fetch 404s and
latches into the "nothing to show" view.

The ``provisional_chat_created`` broadcast normally covers that window with the
page of a chat being created, but it is a transient edge event: the frontend holds
the provisional chat only between ``provisional_chat_created`` and
``provisional_chat_completed``, so any delivery lag longer than the creation itself
leaves no render in which the cover is up. These tests pin the two ways that
happens -- the event missing the window entirely, and the pair arriving
back-to-back -- and assert the panel recovers on its own once the agent
resolves, with no reload and no tab switch. The chat root has the same window from
the other side: its socket's replay can land after it created and selected a chat,
with a chat list that does not name it yet, and the chat must stay shown.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Sequence
from pathlib import Path

import pytest
from playwright.sync_api import Page
from playwright.sync_api import expect

from imbue.chat.accounts import commit_account
from imbue.chat.accounts import mint_account_dir
from imbue.chat.agent_manager import AgentManager
from imbue.chat.config import Config
from imbue.chat.models import AgentStateItem
from imbue.chat.models import CreateFailureKind
from imbue.chat.models import HeldSendSnapshot
from imbue.chat.models import ProvisionalChat
from imbue.chat.models import ProvisionalChatAsShown
from imbue.chat.primitives import ChatId
from imbue.chat.server import create_application
from imbue.chat.testing import RecordingMngrMessenger
from imbue.chat.testing import build_test_state
from imbue.chat.testing import is_chat_frontend_built
from imbue.chat.testing import is_e2e_browser_installed
from imbue.chat.ws_broadcaster import WebSocketBroadcaster
from imbue.chat.wsgi import make_threaded_server_on
from imbue.mngr.utils.polling import wait_for
from imbue.system_interface.testing import listening_loopback_socket


def _playwright_browsers_installed() -> bool:
    """Check whether a launchable browser is present (Fortress or Playwright's cache)."""
    return is_e2e_browser_installed()


pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not _playwright_browsers_installed(), reason="Playwright browsers not installed"),
    # Without a build the Flask server serves a "Frontend not built" placeholder, so every e2e test
    # would ``page.goto()`` and then burn its per-test timeout waiting for selectors that can never appear.
    pytest.mark.skipif(
        not is_chat_frontend_built(),
        reason=("Chat frontend not built (run `cd system && npm run build`); skipping e2e."),
    ),
]

_PRIMARY_AGENT_ID = "agent-primary-0001"
# How long the stand-in ``mngr create`` runs. Long enough that the panel is
# mounted, has 404'd, and has settled into the not-found view well before the
# agent is registered, so recovery is unambiguously driven by the resolution
# rather than by the initial load happening to win the race.
_CREATE_SECONDS = 4
_RECOVERY_TIMEOUT_MS = 20000
# How long the held replay waits past the create: ample for the root to have the create's answer and select the chat.
_ROOT_SELECT_SECONDS = 1.0


class _WithholdProtoCreatedBroadcaster(WebSocketBroadcaster):
    """Withholds ``provisional_chat_created`` so the page of a chat being created never engages.

    ``release_on_completion`` chooses which delivery pathology is modelled: when
    False the event is dropped outright (the socket was down for the whole
    creation window), and when True it is flushed immediately ahead of
    ``provisional_chat_completed`` (a handler thread that fell more than one creation
    window behind). Both leave the frontend without a render in which the
    provisional chat is present. Every other broadcast, including ``chats_updated``, goes
    out untouched.
    """

    # Plain list rather than a field: WebSocketBroadcaster is a pydantic model
    # with ``extra="forbid"``, and pydantic rewrites underscored class
    # attributes into private-attribute descriptors.
    _withheld: list[Callable[[], None]] = []
    _release_on_completion: bool = False

    def broadcast_provisional_chat_created(self, provisional: ProvisionalChatAsShown) -> None:
        def send() -> None:
            WebSocketBroadcaster.broadcast_provisional_chat_created(self, provisional)

        if type(self)._release_on_completion:
            type(self)._withheld.append(send)

    def broadcast_provisional_chat_completed(
        self,
        chat_id: ChatId,
        success: bool,
        error: str | None,
        held_sends: Sequence[HeldSendSnapshot] | None = None,
        failure_kind: CreateFailureKind | None = None,
    ) -> None:
        while type(self)._withheld:
            type(self)._withheld.pop(0)()
        WebSocketBroadcaster.broadcast_provisional_chat_completed(
            self, chat_id=chat_id, success=success, error=error, held_sends=held_sends, failure_kind=failure_kind
        )


class _ReplayHidingAgentManager(AgentManager):
    """Hides in-flight creations from a fresh WebSocket client's connect-time replay.

    The chat page is its own document and connects to the agents WebSocket after its tab
    opened, so the chat app's replay of in-flight provisional chats would cover the creation
    window with the starting page on its own. These tests model
    the window the replay cannot cover -- a page whose socket only comes up after the create
    finished, or that fell a whole creation window behind -- so the replay is what they hide.
    """

    def get_provisional_chats(self) -> list[ProvisionalChat]:
        return []


class _LateReplayListAgentManager(AgentManager):
    """Delivers a socket's connect-time chat list after the create that socket opened before.

    The chat root connects, then creates a chat and selects it; on a loaded machine its replay's
    chat list lands only after that, naming no such chat, and the chat's provisional record follows
    the list. The replay is the only caller of ``get_provisional_chats``, so holding it there until a
    create has minted its chat, and the root has had its answer, delivers the list in that order.
    """

    def get_provisional_chats(self) -> list[ProvisionalChat]:
        replayed = AgentManager.get_provisional_chats(self)
        if not replayed:
            wait_for(
                lambda: len(AgentManager.get_provisional_chats(self)) > 0,
                timeout=15.0,
                error_message="no chat was created while the replay was held",
            )
            threading.Event().wait(_ROOT_SELECT_SECONDS)
        return replayed


def _withholding_broadcaster(release_on_completion: bool) -> WebSocketBroadcaster:
    broadcaster = _WithholdProtoCreatedBroadcaster()
    type(broadcaster)._withheld = []
    type(broadcaster)._release_on_completion = release_on_completion
    return broadcaster


@contextlib.contextmanager
def _serving_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    broadcaster: WebSocketBroadcaster,
    manager_class: type[AgentManager],
) -> Generator[str, None, None]:
    """Serve the real app with a stand-in ``mngr`` that takes ``_CREATE_SECONDS`` to create."""
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    (tmp_path / "agents" / _PRIMARY_AGENT_ID).mkdir(parents=True)

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_mngr = fake_bin / "mngr"
    fake_mngr.write_text(f"#!/bin/sh\nsleep {_CREATE_SECONDS}\nexit 0\n")
    fake_mngr.chmod(0o755)
    # A logged-in `claude`, so the sign-in modal's overlay does not swallow the
    # clicks that drive the "+" menu.
    fake_claude = fake_bin / "claude"
    fake_claude.write_text(
        '#!/bin/sh\necho \'{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "Max"}\'\n'
    )
    fake_claude.chmod(0o755)

    monkeypatch.setenv("MNGR_HOST_DIR", str(tmp_path))
    monkeypatch.setenv("MNGR_AGENT_ID", _PRIMARY_AGENT_ID)
    monkeypatch.setenv("MNGR_AGENT_WORK_DIR", str(work_dir))
    monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ.get('PATH', '')}")
    # A signed-in provider, because the New chat tile opens the chooser instead of
    # creating anything when there is none -- which is the point of the picker, and
    # would make this fixture unable to reach the code it is testing.
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(tmp_path / "accounts"))
    account_id, _ = mint_account_dir()
    commit_account(account_id, "anthropic", "Anthropic")

    manager = manager_class.build(
        broadcaster,
        messenger=RecordingMngrMessenger(),
        mngr_binary=str(fake_mngr),
        # A create writes the chat's fast mode under this root; the default is this package's own data/.
        chat_files_root=tmp_path / "chats",
    )
    with manager._lock:
        manager._agents[_PRIMARY_AGENT_ID] = AgentStateItem(
            id=_PRIMARY_AGENT_ID,
            name="primary",
            state="RUNNING",
            labels={},
            work_dir=str(work_dir),
        )
    manager.note_agent_list_known()

    # The app's config names its port, so the port is held from the pick until the server adopts it.
    with listening_loopback_socket() as listener:
        port = listener.getsockname()[1]
        config = Config(chat_host="127.0.0.1", chat_port=port)
        app = create_application(build_test_state(config=config, agent_manager=manager))
        server = make_threaded_server_on(listener, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    # The health probe, not /api/agents: the manager above is the only source of agents
    # these tests use, and the discovery endpoint would load the repo's real mngr
    # config, which refuses to run under pytest.
    wait_for(
        lambda: _is_serving(base_url),
        timeout=15.0,
        error_message=f"chat app did not start on {base_url}",
    )

    try:
        yield base_url
    finally:
        server.shutdown()
        thread.join(timeout=5.0)


def _is_serving(base_url: str) -> bool:
    try:
        urllib.request.urlopen(f"{base_url}/api/health", timeout=0.5)
    except OSError:
        return False
    return True


def _shown_chat(page: Page) -> Page:
    """The chat page under test, which the browser shows as its own document."""
    return page


def _create_chat_and_open_its_page(page: Page, base_url: str) -> str:
    """Create a chat through the chat app's API and open its page directly; returns its display name.

    The shell docks a chat only once the chat app lists it, and these tests hide the
    in-flight creation from that list on purpose, so the page is opened the way the
    shell's iframe would load it -- by its own URL -- rather than through the New Tab
    page. The create mints the first free "Chat N" display name on its own.
    """
    request = urllib.request.Request(
        f"{base_url}/api/chats/create",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        created = json.loads(response.read())
    page.goto(f"{base_url}/{created['chat_id']}")
    return str(created["display_name"])


@pytest.mark.timeout(120, func_only=False)
def test_not_found_panel_recovers_when_the_agent_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Page
) -> None:
    """A panel that 404s its first events fetch reloads itself once the agent registers.

    With ``provisional_chat_created`` dropped, nothing covers the creation window: the
    panel 404s, shows the "nothing to show" view, and is the state the user is stuck
    in today. It must leave that state on its own -- no reload, no tab switch --
    once ``chats_updated`` names the agent.
    """
    with _serving_workspace(
        tmp_path,
        monkeypatch,
        broadcaster=_withholding_broadcaster(release_on_completion=False),
        manager_class=_ReplayHidingAgentManager,
    ) as base_url:
        # The create minted the first free "Chat N" display name the moment it returned; the
        # machine petname the agent actually runs under was never asked for.
        assert _create_chat_and_open_its_page(page, base_url) == "Chat 1"

        not_found = _shown_chat(page).locator(".message-list-not-found")
        expect(not_found).to_be_visible(timeout=_RECOVERY_TIMEOUT_MS)
        expect(not_found).to_have_count(0, timeout=_RECOVERY_TIMEOUT_MS)
        # Recovered into the transcript view -- empty, since the fresh agent has
        # no messages yet, but a real transcript rather than the error state.
        expect(_shown_chat(page).locator(".message-list-empty")).to_have_count(1, timeout=_RECOVERY_TIMEOUT_MS)


@pytest.mark.timeout(120, func_only=False)
def test_not_found_panel_recovers_when_both_proto_events_arrive_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Page
) -> None:
    """Recovery does not depend on the provisional-chat events being observed separately.

    ``provisional_chat_created`` and ``provisional_chat_completed`` are delivered
    back-to-back here, which is what a client draining a backlog sees. The
    frontend adds and drops the provisional chat inside a single redraw, so the build
    log never renders and the panel is left on the 404 -- the panel must still
    recover from the agent resolving.
    """
    with _serving_workspace(
        tmp_path,
        monkeypatch,
        broadcaster=_withholding_broadcaster(release_on_completion=True),
        manager_class=_ReplayHidingAgentManager,
    ) as base_url:
        _create_chat_and_open_its_page(page, base_url)

        not_found = _shown_chat(page).locator(".message-list-not-found")
        expect(not_found).to_be_visible(timeout=_RECOVERY_TIMEOUT_MS)
        expect(not_found).to_have_count(0, timeout=_RECOVERY_TIMEOUT_MS)
        expect(_shown_chat(page).locator(".message-list-empty")).to_have_count(1, timeout=_RECOVERY_TIMEOUT_MS)


@pytest.mark.timeout(120, func_only=False)
def test_not_found_panel_does_not_poll_the_screen_capture_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Page
) -> None:
    """The not-found view captures the terminal once, not on every redraw.

    ``fetchScreenCapture`` is called from the not-found render and ends in a
    redraw, so a guard that keys on the *result* re-arms itself whenever the
    capture comes back empty -- which is exactly the case here, where the agent
    has no pane to capture. That feedback loop issued hundreds of requests per
    second, each one shelling out to tmux on a real workspace.
    """
    with _serving_workspace(
        tmp_path,
        monkeypatch,
        broadcaster=_withholding_broadcaster(release_on_completion=False),
        manager_class=_ReplayHidingAgentManager,
    ) as base_url:
        screen_requests: list[str] = []
        page.on(
            "request",
            lambda request: screen_requests.append(request.url) if "/screen" in request.url else None,
        )

        _create_chat_and_open_its_page(page, base_url)
        expect(_shown_chat(page).locator(".message-list-not-found")).to_be_visible(timeout=_RECOVERY_TIMEOUT_MS)
        expect(_shown_chat(page).locator(".message-list-not-found")).not_to_be_visible(timeout=_RECOVERY_TIMEOUT_MS)

        # One capture attempt for the agent, however many times the view redrew.
        assert len(screen_requests) <= 2, f"screen capture was polled {len(screen_requests)} times"


def _is_chat_listed(base_url: str, chat_id: str) -> bool:
    with urllib.request.urlopen(f"{base_url}/api/chats", timeout=5) as response:
        return any(chat["chat_id"] == chat_id for chat in json.loads(response.read())["chats"])


@pytest.mark.timeout(120, func_only=False)
def test_a_chat_the_root_created_stays_shown_when_its_replay_lands_after_the_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, page: Page
) -> None:
    """The root keeps the chat its New chat button created selected and shown through a replayed chat list
    that predates the create, and the chat's composer is there once the agent registers."""
    with _serving_workspace(
        tmp_path,
        monkeypatch,
        broadcaster=WebSocketBroadcaster(),
        manager_class=_LateReplayListAgentManager,
    ) as base_url:
        page.goto(f"{base_url}/")
        page.get_by_role("button", name="New chat").click()
        expect(page).to_have_url(re.compile(r"\?chat=agent-"), timeout=_RECOVERY_TIMEOUT_MS)
        chat_id = urllib.parse.parse_qs(urllib.parse.urlparse(page.url).query)["chat"][0]
        wait_for(
            lambda: _is_chat_listed(base_url, chat_id),
            timeout=_RECOVERY_TIMEOUT_MS / 1000,
            error_message=f"{chat_id} never registered",
        )
        shown = page.frame_locator(f'iframe.chat-root-frame[data-chat-id="{chat_id}"]:not([hidden])')
        expect(shown.locator(".message-input-textbox")).to_be_visible(timeout=_RECOVERY_TIMEOUT_MS)
        expect(page).to_have_url(re.compile(rf"\?chat={chat_id}$"))
