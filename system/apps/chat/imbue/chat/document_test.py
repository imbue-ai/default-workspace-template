"""The chat document over the chat app's real Flask app: the page, its probe route, and the client-activity report."""

from pathlib import Path
from uuid import uuid4

import pytest
from app_manifest.registry import APP_CONTRACT_ROUTE
from app_manifest.testing import serving_shell_files
from flask.testing import FlaskClient
from workspace_layout.testing import FakeShell

from imbue.app_sdk.shell_client import SHELL_URL_ENVIRONMENT_VARIABLE
from imbue.chat.agent_manager import AgentManager
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import SeedRole
from imbue.chat.chat_seed import SeedTurn
from imbue.chat.client_activity import client_activity_report
from imbue.chat.client_activity import is_client_activity_reportable
from imbue.chat.client_activity import record_client_message_activity
from imbue.chat.documents import CHAT_AGENT_ID_META_NAME
from imbue.chat.documents import CHAT_ID_META_NAME
from imbue.chat.documents import CHAT_SESSION_ID_META_NAME
from imbue.chat.documents import CHAT_WELCOME_META_NAME
from imbue.chat.documents import FRONTEND_BUILT_HEADER
from imbue.chat.documents import TERMINAL_LABEL_META_NAME
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.models import SendMessageRequest
from imbue.chat.primitives import ChatId
from imbue.chat.server import create_application
from imbue.chat.state import ChatAppState
from imbue.chat.testing import build_test_state
from imbue.chat.testing import seed_agent_state
from imbue.chat.testing import wait_until_true
from imbue.chat.ws_broadcaster import WebSocketBroadcaster


def _agent_id() -> str:
    return f"agent-{uuid4().hex}"


def _state_with_chat(static_directory: Path, chat_id: str) -> tuple[ChatAppState, AgentManager]:
    manager = AgentManager.build(WebSocketBroadcaster())
    seed_agent_state(manager, chat_id, name="Chat-1", labels={"display_name": "Chat 1"})
    manager.note_agent_list_known()
    state = build_test_state(agent_manager=manager)
    state.static_directory = static_directory
    return state, manager


def _write_bundle(static_directory: Path) -> None:
    static_directory.mkdir(parents=True, exist_ok=True)
    (static_directory / "chat.html").write_text("<html><head></head><body>chat</body></html>")


def _client(tmp_path: Path, chat_id: str) -> tuple[FlaskClient, AgentManager]:
    _write_bundle(tmp_path)
    state, manager = _state_with_chat(tmp_path, chat_id)
    return create_application(state).test_client(), manager


def test_the_chat_page_carries_the_chats_identity(tmp_path: Path) -> None:
    chat_id = _agent_id()
    client, _ = _client(tmp_path, chat_id)

    response = client.get(f"/{chat_id}")

    assert response.status_code == 200
    assert response.headers[FRONTEND_BUILT_HEADER] == "true"
    assert response.headers["Cache-Control"] == "no-store"
    assert f'<meta name="{CHAT_ID_META_NAME}" content="{chat_id}">' in response.text
    assert f'<meta name="{CHAT_AGENT_ID_META_NAME}" content="">' in response.text
    assert f'<meta name="{CHAT_SESSION_ID_META_NAME}" content="">' in response.text
    assert "chat</body>" in response.text


def test_a_subagent_page_names_its_chat_agent_and_session(tmp_path: Path) -> None:
    chat_id = _agent_id()
    client, _ = _client(tmp_path, chat_id)
    session_id = uuid4().hex

    response = client.get(f"/{chat_id}.{chat_id}.{session_id}")

    assert response.status_code == 200
    assert f'<meta name="{CHAT_ID_META_NAME}" content="{chat_id}">' in response.text
    assert f'<meta name="{CHAT_AGENT_ID_META_NAME}" content="{chat_id}">' in response.text
    assert f'<meta name="{CHAT_SESSION_ID_META_NAME}" content="{session_id}">' in response.text


def test_the_chat_page_says_whether_its_chat_is_the_welcome_chat_with_its_welcome_unanswered(tmp_path: Path) -> None:
    """The welcome chat's page holds the welcome before the chat list reaches it, so its document says which chat it
    shows. The tag is the chat's, as its kind is: a subagent view of the welcome chat carries it too, and a chat
    seeded on another conversation, a chat on an agent, and a chat the app has not heard of all say no. Once the
    welcome is answered the welcome chat says no as well, so a browser that never saw the welcome holds nothing for
    it."""
    _write_bundle(tmp_path / "static")
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
    manager.note_agent_list_known()
    state = build_test_state(agent_manager=manager)
    state.static_directory = tmp_path / "static"
    client = create_application(state).test_client()
    welcome_chat_id = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True).chat_id
    seeded_chat_id = manager.seed_chat(
        "Getting started", (SeedTurn(role=SeedRole.ASSISTANT, text="Software that works for you."),)
    ).chat_id
    listed_chat_id = _agent_id()
    seed_agent_state(manager, listed_chat_id, name="Chat-1", labels={"display_name": "Chat 1"})

    pages_of_the_welcome_chat = (welcome_chat_id, f"{welcome_chat_id}.{welcome_chat_id}.{uuid4().hex}")
    pages_of_other_chats = (seeded_chat_id, listed_chat_id, _agent_id())

    for key in pages_of_the_welcome_chat:
        assert f'<meta name="{CHAT_WELCOME_META_NAME}" content="true">' in client.get(f"/{key}").text
    for key in pages_of_other_chats:
        assert f'<meta name="{CHAT_WELCOME_META_NAME}" content="false">' in client.get(f"/{key}").text
    manager.advance_first_run_tree(ChatId(welcome_chat_id), "Hello")
    for key in pages_of_the_welcome_chat:
        assert f'<meta name="{CHAT_WELCOME_META_NAME}" content="false">' in client.get(f"/{key}").text


def test_a_two_part_key_is_not_a_page(tmp_path: Path) -> None:
    """The pre-split subagent key shape (``<chat>.<session>``) names nothing now."""
    chat_id = _agent_id()
    client, _ = _client(tmp_path, chat_id)

    assert client.get(f"/{chat_id}.{uuid4().hex}").status_code == 404


def test_the_chat_page_carries_the_terminal_apps_origin_label(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The page derives the terminal app's origin (its terminal back face) from the label the
    registry holds for the terminal, read per request; with no terminal registered the tag is
    present and empty, so the page falls back to the default label rather than a missing tag."""
    registry = tmp_path / "registry" / "apps.toml"
    registry.parent.mkdir()
    registry.write_text('[[apps]]\nname = "terminal"\nurl = "http://localhost:7681"\nlabel = "terminal-x7k9q2w1"\n')
    monkeypatch.setenv("MINDS_APPS_FILE", str(registry))
    chat_id = _agent_id()
    client, _ = _client(tmp_path / "static", chat_id)

    with_terminal = client.get(f"/{chat_id}")
    registry.write_text('[[apps]]\nname = "browser"\nurl = "http://localhost:8081"\nlabel = "browser-aaaa1111"\n')
    without_terminal = client.get(f"/{chat_id}")

    assert f'<meta name="{TERMINAL_LABEL_META_NAME}" content="terminal-x7k9q2w1">' in with_terminal.text
    assert f'<meta name="{TERMINAL_LABEL_META_NAME}" content="">' in without_terminal.text


def test_a_chat_page_without_a_bundle_is_the_not_built_placeholder(tmp_path: Path) -> None:
    chat_id = _agent_id()
    state, _ = _state_with_chat(tmp_path / "missing", chat_id)
    client = create_application(state).test_client()

    response = client.get(f"/{chat_id}")

    assert response.status_code == 200
    assert response.headers[FRONTEND_BUILT_HEADER] == "false"
    assert "Chat isn't available in this workspace right now." in response.text


def test_the_chat_origin_serves_the_shells_app_contract_for_the_not_built_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = _client(tmp_path / "static", _agent_id())

    # The suite's shell URL is a port nothing listens on.
    missing = client.get(APP_CONTRACT_ROUTE)
    with serving_shell_files({APP_CONTRACT_ROUTE: b"export function connectToShell() {}\n"}) as shell_url:
        monkeypatch.setenv(SHELL_URL_ENVIRONMENT_VARIABLE, shell_url)
        served = client.get(APP_CONTRACT_ROUTE)

    assert missing.status_code == 404
    assert served.status_code == 200
    assert served.mimetype == "text/javascript"
    assert served.text == "export function connectToShell() {}\n"


def test_the_health_route_reports_the_bundle(tmp_path: Path) -> None:
    client, _ = _client(tmp_path, _agent_id())
    health = client.get("/api/health").get_json()
    assert health["status"] == "ok"
    assert health["is_frontend_built"] is True
    # A never-started manager follows nothing, which the probe says rather than hides.
    assert health["agent_events"]["is_stream_healthy"] is False


def test_a_send_is_reported_to_the_shell_only_with_a_client_and_a_desktop() -> None:
    chat_id = ChatId("agent-1")
    framed = SendMessageRequest(message="hello", client_id="c1", desktop_id="home")
    assert is_client_activity_reportable(framed)
    assert not is_client_activity_reportable(SendMessageRequest(message="hello", client_id="c1"))
    assert not is_client_activity_reportable(SendMessageRequest(message="hello", desktop_id="home"))
    assert client_activity_report(chat_id, framed, is_owner=True).model_dump(mode="json") == {
        "client_id": "c1",
        "desktop_id": "home",
        "kind": "message",
        "app": "chat",
        "key": "agent-1",
        "text": "hello",
        "is_owner": True,
    }
    assert client_activity_report(chat_id, framed, is_owner=False).is_owner is False


def test_a_framed_send_is_reported_to_the_shell() -> None:
    chat_id = ChatId("agent-1")
    framed = SendMessageRequest(message="hello", client_id="c1", desktop_id="home")
    shell = FakeShell()
    record_client_message_activity(
        shell, chat_id, SendMessageRequest(message="unframed"), is_secondary=False, is_owner=True
    )
    # A secondary chat's send is as framed as any, and still reaches no shell.
    record_client_message_activity(shell, chat_id, framed, is_secondary=True, is_owner=True)
    # A client or desktop the shell would refuse is not reported at all.
    unusable = SendMessageRequest(message="hello", client_id="../c1", desktop_id="home")
    record_client_message_activity(shell, chat_id, unusable, is_secondary=False, is_owner=True)
    record_client_message_activity(shell, chat_id, framed, is_secondary=False, is_owner=False)
    wait_until_true(
        lambda: shell.activities == [client_activity_report(chat_id, framed, is_owner=False)],
        5.0,
        "the client-activity report",
    )


def test_the_terminal_label_prefers_the_pty_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = tmp_path / "registry" / "apps.toml"
    registry.parent.mkdir()
    registry.write_text(
        '[[apps]]\nname = "terminal"\nurl = "http://localhost:7681"\nlabel = "terminal-x7k9q2w1"\n\n'
        '[[apps]]\nname = "terminal-pty"\nurl = "http://localhost:7683"\nlabel = "terminal-pty-a1b2c3d4"\ninternal = true\n'
    )
    monkeypatch.setenv("MINDS_APPS_FILE", str(registry))
    chat_id = _agent_id()
    client, _ = _client(tmp_path / "static", chat_id)

    response = client.get(f"/{chat_id}")

    assert f'<meta name="{TERMINAL_LABEL_META_NAME}" content="terminal-pty-a1b2c3d4">' in response.text


def test_the_root_serves_the_chat_root_document_and_the_retired_launch_paths_are_not_found(tmp_path: Path) -> None:
    chat_id = _agent_id()
    client, _ = _client(tmp_path, chat_id)
    (tmp_path / "root.html").write_text("<html><head></head><body>root</body></html>")

    for search in ("?chat=" + chat_id, "?chat=" + chat_id + "&intake=tok", "?intake=tok"):
        response = client.get("/" + search)
        assert response.status_code == 200
        assert response.headers[FRONTEND_BUILT_HEADER] == "true"
        assert response.headers["Cache-Control"] == "no-store"
        assert "root</body>" in response.text
        assert CHAT_ID_META_NAME not in response.text
        assert f'<meta name="{TERMINAL_LABEL_META_NAME}" content="">' in response.text
    # A page path never creates or sends anything (post-launch-paths plan section 3.9).
    assert client.get("/new?message=hello").status_code == 404
    assert client.get("/send?message=hello").status_code == 404


def test_the_root_without_a_bundle_is_the_not_built_placeholder(tmp_path: Path) -> None:
    client, _ = _client(tmp_path, _agent_id())

    response = client.get("/")

    assert response.status_code == 200
    assert response.headers[FRONTEND_BUILT_HEADER] == "false"


def test_rename_route_maps_the_managers_refusals(tmp_path: Path) -> None:
    chat_id = _agent_id()
    client, _ = _client(tmp_path, chat_id)

    # A name with no usable characters is the manager's own refusal, answered as a bad request.
    unusable = client.post(f"/api/chats/{chat_id}/rename", json={"title": "---"})
    assert unusable.status_code == 400
    assert "usable" in unusable.get_json()["detail"]
    assert client.post(f"/api/chats/{chat_id}/rename", json={"title": ""}).status_code == 400
    assert client.post(f"/api/chats/{_agent_id()}/rename", json={"title": "x"}).status_code == 404
