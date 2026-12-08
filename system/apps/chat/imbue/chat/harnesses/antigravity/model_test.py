"""Unit tests for antigravity's model resolver and the session's live option set."""

import json
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import NoReturn

import pytest

from imbue.chat.agent_discovery import AgentInfo
from imbue.chat.harnesses.antigravity.account_binding import AntigravityAccountBinding
from imbue.chat.harnesses.antigravity.account_binding import get_agent_agy_home
from imbue.chat.harnesses.antigravity.model import ANTIGRAVITY_CATALOG
from imbue.chat.harnesses.antigravity.model import AntigravityModelResolver
from imbue.chat.harnesses.antigravity.model import model_command
from imbue.chat.harnesses.antigravity.model_list import AgyModelList
from imbue.chat.harnesses.antigravity.model_list import AgyModelListSnapshot
from imbue.chat.harnesses.antigravity.model_list import agy_model_list_to_options
from imbue.chat.harnesses.antigravity.queue_tracker import OUTBOX_FILENAME
from imbue.chat.harnesses.antigravity.queue_tracker import drop_tracker
from imbue.chat.harnesses.antigravity.queue_tracker import get_tracker
from imbue.chat.harnesses.antigravity.session import AntigravityHarnessSession
from imbue.chat.harnesses.antigravity.testing import ScriptedAgyFetch
from imbue.chat.harnesses.antigravity.testing import build_agent_info
from imbue.chat.harnesses.antigravity.testing import load_captured_model_list
from imbue.chat.harnesses.antigravity.testing import refuse_to_type
from imbue.chat.harnesses.antigravity.testing import write_agent_model_list
from imbue.chat.harnesses.antigravity.testing import write_agy_model_list
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import InvalidModelPickError
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import validate_model_pick
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps
from imbue.imbue_common.model_update import to_update


@pytest.mark.parametrize(
    ("model_id", "effort", "expected_command"),
    [
        ("gemini-4-hydrogen", "low", "/model gemini-4-hydrogen-low"),
        ("gemini-4-hydrogen", "xhigh", "/model gemini-4-hydrogen-xhigh"),
        # A bare base slug starts the model at agy's default effort.
        ("gemini-4-hydrogen", None, "/model gemini-4-hydrogen"),
        ("gemini-pro-orchestrator-neon", None, "/model gemini-pro-orchestrator-neon"),
    ],
)
def test_model_command_names_the_model_at_its_effort(model_id: str, effort: str | None, expected_command: str) -> None:
    assert model_command(ModelIdentity(model_id=model_id, effort=effort, fast=False)) == expected_command


def _agent_info(tmp_path: Path) -> AgentInfo:
    agent_info = build_agent_info(tmp_path / "agent")
    drop_tracker(agent_info.id)
    return agent_info


def _held_command(agent_info: AgentInfo) -> str | None:
    tracker = get_tracker(agent_info.id, agent_info.agent_state_dir / OUTBOX_FILENAME, "")
    return tracker.model_command()


def _just_fetched(name: str) -> AgyModelListSnapshot:
    """A captured list as a fetch that finished a moment ago, which a picker open does not repeat."""
    captured = load_captured_model_list(name)
    return captured.model_copy_update(to_update(captured.field_ref().fetched_at, datetime.now(timezone.utc)))


def _signed_in_account(tmp_path: Path, name: str, snapshot: AgyModelListSnapshot | None) -> Path:
    """An account folder holding agy's token and, unless ``snapshot`` is None, the last fetch of its models."""
    account_dir = tmp_path / "accounts" / name
    token_path = AntigravityAccountBinding().account_credential_path(account_dir)
    token_path.parent.mkdir(parents=True)
    token_path.write_text("{}")
    if snapshot is not None:
        write_agy_model_list(account_dir, snapshot)
    return account_dir


class _ModelLists:
    """One ``AgyModelList`` per home, all fetching through ``fetch``, as the process registry hands them out."""

    def __init__(self, fetch: ScriptedAgyFetch) -> None:
        self.fetch = fetch
        self._by_home: dict[Path, AgyModelList] = {}

    def __call__(self, home_dir: Path) -> AgyModelList:
        return self._by_home.setdefault(home_dir, AgyModelList.build(home_dir, self.fetch))


def _session(agent_info: AgentInfo, model_lists: _ModelLists) -> AntigravityHarnessSession:
    def unused(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("unused")

    state_dir = agent_info.agent_state_dir
    return AntigravityHarnessSession.build(
        SessionDeps(
            harness=HarnessType.ANTIGRAVITY,
            state_dir=state_dir,
            model_state_path=state_dir / "model_state.json",
            send_to_harness=lambda text, is_resent_when_unsure: SendOutcome.OK,
            notify_agents_changed=lambda: None,
            is_harness_starting_up=lambda: False,
            is_tracked=lambda: True,
            on_queue_snapshot=lambda snapshot: None,
            on_user_turn=lambda event: None,
            recompute_activity=lambda: None,
            clear_queue_state=lambda: None,
            catalog_options=lambda: ANTIGRAVITY_CATALOG.options,
            build_interrupter=unused,
            build_shoulder_tap=lambda agent_info: None,
        ),
        model_lists,
    )


def _record_model_state(agent_info: AgentInfo, state: dict[str, str]) -> None:
    agent_info.agent_state_dir.mkdir(parents=True, exist_ok=True)
    (agent_info.agent_state_dir / "model_state.json").write_text(json.dumps(state))


def _come_up(agent_info: AgentInfo, session: AntigravityHarnessSession) -> None:
    get_agent_agy_home(agent_info.agent_state_dir).mkdir(parents=True, exist_ok=True)
    session.ensure_live()


def test_a_switch_holds_its_command_for_the_worker(tmp_path: Path) -> None:
    agent_info = _agent_info(tmp_path)
    write_agent_model_list(agent_info, load_captured_model_list("starter_plan"))
    result = AntigravityModelResolver.build(agent_info).switch(
        ModelIdentity(model_id="gemini-4-hydrogen", effort="medium", fast=False),
        frozenset({ModelAxis.EFFORT}),
        refuse_to_type,
    )
    assert result.ok
    assert _held_command(agent_info) == "/model gemini-4-hydrogen-medium"


def test_a_switch_that_changes_neither_model_nor_effort_holds_nothing(tmp_path: Path) -> None:
    agent_info = _agent_info(tmp_path)
    write_agent_model_list(agent_info, load_captured_model_list("starter_plan"))
    result = AntigravityModelResolver.build(agent_info).switch(
        ModelIdentity(model_id="gemini-4-hydrogen", effort="high", fast=False), frozenset(), refuse_to_type
    )
    assert result.ok
    assert _held_command(agent_info) is None


def test_the_picker_offers_the_list_of_the_account_the_agent_is_bound_to(tmp_path: Path) -> None:
    """The list is the account's: agy is asked as the account folder the agent's token links to."""
    agent_info = _agent_info(tmp_path)
    account_dir = _signed_in_account(tmp_path, "paid", _just_fetched("paid_plan"))
    AntigravityAccountBinding().rebind_agent(account_dir, agent_info.agent_state_dir)
    model_lists = _ModelLists(ScriptedAgyFetch())

    offered = AntigravityModelResolver.build(agent_info, model_lists).list_offered_options()

    assert offered == agy_model_list_to_options(load_captured_model_list("paid_plan"))
    assert model_lists.fetch.homes == []


def test_a_pick_from_the_account_a_chat_moves_to_is_accepted_at_once(tmp_path: Path) -> None:
    """A rebind keeps the agent and repoints its token at the new account. The pick the switch dialog
    offered came from the NEW account's list, so the agent is checked against that list, not the one
    kept while it ran as the old account."""
    agent_info = _agent_info(tmp_path)
    starter_dir = _signed_in_account(tmp_path, "starter", _just_fetched("starter_plan"))
    paid_dir = _signed_in_account(tmp_path, "paid", _just_fetched("paid_plan"))
    model_lists = _ModelLists(ScriptedAgyFetch())
    binding = AntigravityAccountBinding()
    binding.rebind_agent(starter_dir, agent_info.agent_state_dir)
    _record_model_state(agent_info, {"model": "Gemini 4 Hydrogen", "effort": "high"})
    session = _session(agent_info, model_lists)
    with pytest.raises(InvalidModelPickError):
        validate_model_pick(session.switch_options(), "gemini-4-neon", "medium", fast=False)

    binding.rebind_agent(paid_dir, agent_info.agent_state_dir)

    validate_model_pick(
        AntigravityModelResolver.build(agent_info, model_lists).list_offered_options(),
        "gemini-4-neon",
        "medium",
        fast=False,
    )
    validate_model_pick(session.switch_options(), "gemini-4-neon", "medium", fast=False)
    assert model_lists.fetch.homes == []


def test_an_account_is_asked_through_its_own_folder(tmp_path: Path) -> None:
    """The switch dialog asks about an account no agent runs on yet: its folder is the HOME agy is run as."""
    captured = load_captured_model_list("starter_plan")
    model_lists = _ModelLists(ScriptedAgyFetch(captured))

    options = AntigravityModelResolver.list_account_options(tmp_path / "account", model_lists)

    assert model_lists.fetch.homes == [tmp_path / "account"]
    assert options == agy_model_list_to_options(captured)


def test_a_listed_model_matches_without_a_fetch(tmp_path: Path) -> None:
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    _record_model_state(agent_info, {"model": "Gemini 4 Hydrogen", "effort": "medium"})
    model_lists = _ModelLists(ScriptedAgyFetch(captured))
    session = _session(agent_info, model_lists)

    _come_up(agent_info, session)

    assert session.switch_options() == agy_model_list_to_options(captured)
    assert model_lists.fetch.homes == []


def test_an_unlisted_live_model_is_rendered_and_fetched_for_once(tmp_path: Path) -> None:
    """The agent runs a model the kept list does not name -- its agy downloaded a newer list, or Google
    moved its default. The chip still shows it, and the sweep starts one fetch for it, however many
    passes see it before that fetch lands, or if the model never shows up in one."""
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    _record_model_state(agent_info, {"model": "Gemini 4 Neon", "effort": "medium"})
    model_lists = _ModelLists(ScriptedAgyFetch(captured))
    session = _session(agent_info, model_lists)

    options = session.switch_options()
    assert model_lists.fetch.homes == []
    _come_up(agent_info, session)
    assert model_lists.fetch.called.wait(timeout=10)
    _come_up(agent_info, session)

    matched = match_option(ModelIdentity(model_id="Gemini 4 Neon", effort="medium", fast=False), options)
    assert matched is not None
    assert (matched.label, [effort.level for effort in matched.efforts], matched.in_picker) == (
        "Gemini 4 Neon",
        ["medium"],
        False,
    )
    assert len(model_lists.fetch.homes) == 1


def test_a_carried_pick_of_an_unlisted_model_types_nothing(tmp_path: Path) -> None:
    """A rebind carries the chat's model, which can be one the list does not name. The restarted agent
    still reports it, so the pick validates against its derived option, but its id is a display
    name `/model` does not take, and the agent is already on it."""
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    _record_model_state(agent_info, {"model": "Gemini 4 Neon", "effort": "medium"})
    validate_model_pick(
        _session(agent_info, _ModelLists(ScriptedAgyFetch(captured))).switch_options(),
        "Gemini 4 Neon",
        "medium",
        fast=False,
    )

    result = AntigravityModelResolver.build(agent_info).switch(
        ModelIdentity(model_id="Gemini 4 Neon", effort="medium", fast=False), frozenset(ModelAxis), refuse_to_type
    )

    assert result.ok
    assert _held_command(agent_info) is None


def test_an_agent_coming_up_fetches_its_list_once_its_agy_home_exists(tmp_path: Path) -> None:
    agent_info = _agent_info(tmp_path)
    model_lists = _ModelLists(ScriptedAgyFetch(load_captured_model_list("starter_plan")))
    session = _session(agent_info, model_lists)

    session.ensure_live()
    assert model_lists.fetch.homes == []

    _come_up(agent_info, session)
    assert model_lists.fetch.called.wait(timeout=10)
    _come_up(agent_info, session)
    assert len(model_lists.fetch.homes) == 1


def test_a_rebind_onto_an_account_with_no_list_fetches_that_accounts_list(tmp_path: Path) -> None:
    """The sweep's first fetch is the account's, not the agent's: an agent that already fetched for
    one account fetches again when a rebind moves it onto an account no list was kept for."""
    agent_info = _agent_info(tmp_path)
    first_dir = _signed_in_account(tmp_path, "first", None)
    second_dir = _signed_in_account(tmp_path, "second", None)
    binding = AntigravityAccountBinding()
    binding.rebind_agent(first_dir, agent_info.agent_state_dir)
    model_lists = _ModelLists(ScriptedAgyFetch(load_captured_model_list("starter_plan")))
    session = _session(agent_info, model_lists)
    _come_up(agent_info, session)
    assert model_lists.fetch.called.wait(timeout=4)
    model_lists.fetch.called.clear()

    binding.rebind_agent(second_dir, agent_info.agent_state_dir)
    session.ensure_live()

    assert model_lists.fetch.called.wait(timeout=4)
    assert model_lists.fetch.homes == [first_dir, second_dir]
