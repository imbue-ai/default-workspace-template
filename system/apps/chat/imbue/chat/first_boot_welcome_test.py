import threading
from pathlib import Path

import pytest

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.chat.agent_manager import AgentManager
from imbue.chat.chat_seed import FIRST_RUN_WELCOME
from imbue.chat.chat_seed import is_first_run_seed
from imbue.chat.chat_seed import read_seed_events
from imbue.chat.chat_seed import read_seed_first_message
from imbue.chat.chat_seed import seed_event_id
from imbue.chat.first_boot_welcome import OWES_WELCOME_CHAT_RELATIVE_PATH
from imbue.chat.first_boot_welcome import hand_over_to_first_chat
from imbue.chat.first_boot_welcome import held_handover_path
from imbue.chat.first_boot_welcome import open_welcome_chat_owed_from_first_boot
from imbue.chat.identity import IN_WORKSPACE_ONLY_DETAIL
from imbue.chat.main_chat import MAIN_CHAT_NAME
from imbue.chat.models import FirstChatHandover
from imbue.chat.models import FirstChatHandoverOutcome
from imbue.chat.models import FirstChatHandoverResponse
from imbue.chat.server import create_application
from imbue.chat.testing import build_test_state
from imbue.chat.ws_broadcaster import WebSocketBroadcaster

_HANDOVER = FirstChatHandover(
    turn_text="**Pantry** is installed in this workspace. Setting it up continues here once you sign in.",
    first_message="/install-app https://github.com/example/pantry",
)
_HANDOVER_PATH = "/api/chats/first-chat-handover"


def _manager_that_knows_its_agents(chat_files_root: Path) -> AgentManager:
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=chat_files_root)
    manager.note_agent_list_known()
    return manager


def _owe_a_welcome_chat(workspace_root: Path) -> Path:
    owed = workspace_root / OWES_WELCOME_CHAT_RELATIVE_PATH
    owed.parent.mkdir(parents=True)
    owed.touch()
    return owed


def test_a_first_boot_opens_the_first_run_chat_once(tmp_path: Path) -> None:
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    (welcome,) = manager.get_provisional_chats()
    assert welcome.name == MAIN_CHAT_NAME
    assert is_first_run_seed(chats_root / welcome.chat_id)
    assert manager.is_first_run_provider_step_pending() is True
    assert not owed.exists()

    # A later start of the app, with the debt settled, opens nothing more.
    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())
    assert len(manager.get_provisional_chats()) == 1


def test_a_workspace_that_owes_no_welcome_chat_gets_none(tmp_path: Path) -> None:
    manager = _manager_that_knows_its_agents(tmp_path / "chats")

    open_welcome_chat_owed_from_first_boot(manager, tmp_path / OWES_WELCOME_CHAT_RELATIVE_PATH, threading.Event())

    assert manager.get_provisional_chats() == []


def test_a_client_that_seeded_first_leaves_the_one_chat_and_the_debt_settled(tmp_path: Path) -> None:
    manager = _manager_that_knows_its_agents(tmp_path / "chats")
    owed = _owe_a_welcome_chat(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()
    seeded = client.post("/api/chats/seed", json={"title": "Welcome", "turns": [], "is_first_run": True})
    assert seeded.status_code == 201

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    assert [chat.chat_id for chat in manager.get_provisional_chats()] == [seeded.get_json()["chat_id"]]
    assert not owed.exists()


def test_a_client_that_seeded_its_own_turns_first_keeps_its_chat_and_owes_no_provider_page(tmp_path: Path) -> None:
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    seeded = manager.seed_chat(MAIN_CHAT_NAME, ())

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    assert [chat.chat_id for chat in manager.get_provisional_chats()] == [seeded.chat_id]
    assert not is_first_run_seed(chats_root / seeded.chat_id)
    assert manager.is_first_run_provider_step_pending() is False
    assert not owed.exists()


def test_a_client_that_seeds_after_the_workspace_did_is_answered_the_same_chat(tmp_path: Path) -> None:
    manager = _manager_that_knows_its_agents(tmp_path / "chats")
    owed = _owe_a_welcome_chat(tmp_path)
    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())
    (welcome,) = manager.get_provisional_chats()
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    seeded = client.post("/api/chats/seed", json={"title": "Welcome", "turns": [], "is_first_run": True})

    assert seeded.status_code == 201
    assert seeded.get_json()["chat_id"] == welcome.chat_id
    assert len(manager.get_provisional_chats()) == 1


def test_the_debt_stays_while_the_app_stops_before_it_knows_its_agents(tmp_path: Path) -> None:
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
    owed = _owe_a_welcome_chat(tmp_path)
    is_stopping = threading.Event()
    is_stopping.set()

    open_welcome_chat_owed_from_first_boot(manager, owed, is_stopping)

    assert owed.exists()
    assert manager.get_provisional_chats() == []


def test_the_debt_stays_when_the_chat_cannot_be_written(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "taken"
    not_a_directory.write_text("")
    manager = _manager_that_knows_its_agents(not_a_directory / "chats")
    owed = _owe_a_welcome_chat(tmp_path)

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    assert owed.exists()
    assert manager.get_provisional_chats() == []


def _seed_texts(chats_root: Path, chat_id: str) -> list[str]:
    return [event["text"] for event in read_seed_events(chats_root / chat_id)]


def test_a_handover_for_a_chat_still_owed_is_kept_across_a_restart_and_the_chat_is_opened_on_it(
    tmp_path: Path,
) -> None:
    chats_root = tmp_path / "chats"
    owed = _owe_a_welcome_chat(tmp_path)
    before_the_restart = _manager_that_knows_its_agents(chats_root)

    answer = hand_over_to_first_chat(before_the_restart, owed, _HANDOVER)

    assert answer == FirstChatHandoverResponse(outcome=FirstChatHandoverOutcome.KEPT, chat_id=None)
    assert before_the_restart.get_provisional_chats() == []
    assert owed.exists()
    assert FirstChatHandover.model_validate_json(held_handover_path(owed).read_text()) == _HANDOVER

    manager = _manager_that_knows_its_agents(chats_root)
    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    (welcome,) = manager.get_provisional_chats()
    assert welcome.name == MAIN_CHAT_NAME
    assert is_first_run_seed(chats_root / welcome.chat_id)
    assert _seed_texts(chats_root, welcome.chat_id) == [
        *(turn.text for turn in FIRST_RUN_WELCOME),
        _HANDOVER.turn_text,
    ]
    assert read_seed_first_message(chats_root / welcome.chat_id) == _HANDOVER.first_message
    suggestions = manager.get_chat_suggestions(welcome.chat_id)
    assert suggestions is not None
    assert suggestions.after_event_id == seed_event_id(welcome.chat_id, len(FIRST_RUN_WELCOME))
    assert not held_handover_path(owed).exists()
    assert not owed.exists()


def test_a_handover_is_taken_by_the_welcome_chat_the_workspace_has_opened(tmp_path: Path) -> None:
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())
    (welcome,) = manager.get_provisional_chats()

    answer = hand_over_to_first_chat(manager, owed, _HANDOVER)

    assert answer == FirstChatHandoverResponse(outcome=FirstChatHandoverOutcome.TAKEN, chat_id=welcome.chat_id)
    assert _seed_texts(chats_root, welcome.chat_id)[-1] == _HANDOVER.turn_text
    assert read_seed_first_message(chats_root / welcome.chat_id) == _HANDOVER.first_message
    assert not held_handover_path(owed).exists()


def test_a_handover_is_not_taken_where_no_welcome_chat_is_open_or_owed(tmp_path: Path) -> None:
    manager = _manager_that_knows_its_agents(tmp_path / "chats")
    owed = tmp_path / OWES_WELCOME_CHAT_RELATIVE_PATH

    answer = hand_over_to_first_chat(manager, owed, _HANDOVER)

    assert answer == FirstChatHandoverResponse(outcome=FirstChatHandoverOutcome.NOT_TAKEN, chat_id=None)
    assert not held_handover_path(owed).exists()
    assert manager.get_provisional_chats() == []


def test_a_handover_kept_for_a_chat_a_client_then_seeded_on_its_own_turns_is_dropped_with_the_debt(
    tmp_path: Path,
) -> None:
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    assert hand_over_to_first_chat(manager, owed, _HANDOVER).outcome is FirstChatHandoverOutcome.KEPT
    seeded = manager.seed_chat(MAIN_CHAT_NAME, ())

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    assert [chat.chat_id for chat in manager.get_provisional_chats()] == [seeded.chat_id]
    assert read_seed_events(chats_root / seeded.chat_id) == []
    assert read_seed_first_message(chats_root / seeded.chat_id) == ""
    assert not held_handover_path(owed).exists()
    assert not owed.exists()


def test_a_handover_kept_for_a_first_run_chat_a_client_then_opened_is_taken_by_that_chat(tmp_path: Path) -> None:
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    assert hand_over_to_first_chat(manager, owed, _HANDOVER).outcome is FirstChatHandoverOutcome.KEPT
    seeded = manager.seed_chat(MAIN_CHAT_NAME, FIRST_RUN_WELCOME, is_first_run=True)

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    assert [chat.chat_id for chat in manager.get_provisional_chats()] == [seeded.chat_id]
    assert _seed_texts(chats_root, seeded.chat_id)[-1] == _HANDOVER.turn_text
    assert read_seed_first_message(chats_root / seeded.chat_id) == _HANDOVER.first_message
    assert not held_handover_path(owed).exists()


def test_a_kept_handover_that_cannot_be_read_is_removed_and_the_chat_opens_on_its_welcome_alone(
    tmp_path: Path,
) -> None:
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    held_handover_path(owed).write_text('{"turn_text": ')

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    (welcome,) = manager.get_provisional_chats()
    assert _seed_texts(chats_root, welcome.chat_id) == [turn.text for turn in FIRST_RUN_WELCOME]
    assert read_seed_first_message(chats_root / welcome.chat_id) == ""
    assert not held_handover_path(owed).exists()
    assert not owed.exists()


def test_the_kept_handover_stays_with_the_debt_when_the_chat_cannot_be_written(tmp_path: Path) -> None:
    not_a_directory = tmp_path / "taken"
    not_a_directory.write_text("")
    manager = _manager_that_knows_its_agents(not_a_directory / "chats")
    owed = _owe_a_welcome_chat(tmp_path)
    assert hand_over_to_first_chat(manager, owed, _HANDOVER).outcome is FirstChatHandoverOutcome.KEPT

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())

    assert owed.exists()
    assert held_handover_path(owed).exists()


def test_the_handover_route_answers_a_program_inside_the_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    kept = client.post(_HANDOVER_PATH, json=_HANDOVER.model_dump())

    assert (kept.status_code, kept.get_json()) == (200, {"outcome": "kept", "chat_id": None})
    assert held_handover_path(owed).exists()

    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())
    (welcome,) = manager.get_provisional_chats()
    taken = client.post(_HANDOVER_PATH, json={"first_message": "/install-app https://github.com/example/shelf"})

    assert (taken.status_code, taken.get_json()) == (200, {"outcome": "taken", "chat_id": welcome.chat_id})
    assert read_seed_first_message(chats_root / welcome.chat_id) == "/install-app https://github.com/example/shelf"
    assert len(read_seed_events(chats_root / welcome.chat_id)) == len(FIRST_RUN_WELCOME) + 1


@pytest.mark.parametrize(
    "identity",
    [
        RequestIdentity(owner=True),
        RequestIdentity(owner=True, user_id="user-owner-9c21", email="owner@example.com"),
        RequestIdentity(owner=False, user_id="user-bob-4471", email="bob@example.com"),
    ],
    ids=["the owner", "the owner's account", "a visitor"],
)
def test_the_handover_route_refuses_a_request_a_proxy_stamped(
    identity: RequestIdentity, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    chats_root = tmp_path / "chats"
    manager = _manager_that_knows_its_agents(chats_root)
    owed = _owe_a_welcome_chat(tmp_path)
    open_welcome_chat_owed_from_first_boot(manager, owed, threading.Event())
    (welcome,) = manager.get_provisional_chats()
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    refused = client.post(
        _HANDOVER_PATH,
        json=_HANDOVER.model_dump(),
        headers={IDENTITY_HEADER: identity.model_dump_json(exclude_none=True)},
    )

    assert (refused.status_code, refused.get_json()) == (403, {"detail": IN_WORKSPACE_ONLY_DETAIL})
    assert _seed_texts(chats_root, welcome.chat_id) == [turn.text for turn in FIRST_RUN_WELCOME]
    assert read_seed_first_message(chats_root / welcome.chat_id) == ""


def test_the_handover_route_waits_for_the_agent_list_and_refuses_a_body_with_nothing_to_hand_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    manager = AgentManager.build(WebSocketBroadcaster(), chat_files_root=tmp_path / "chats")
    owed = _owe_a_welcome_chat(tmp_path)
    client = create_application(build_test_state(agent_manager=manager)).test_client()

    assert client.post(_HANDOVER_PATH, json=_HANDOVER.model_dump()).status_code == 503
    assert not held_handover_path(owed).exists()

    manager.note_agent_list_known()
    assert client.post(_HANDOVER_PATH, json={"turn_text": " ", "first_message": ""}).status_code == 400
    assert not held_handover_path(owed).exists()
