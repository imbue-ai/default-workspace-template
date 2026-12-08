"""Unit tests for antigravity's model resolver and the session's live option set."""

import json
import threading
from pathlib import Path
from typing import NoReturn

import pytest

from imbue.chat.agent_discovery import AgentInfo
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
from imbue.chat.harnesses.antigravity.testing import build_agent_info
from imbue.chat.harnesses.antigravity.testing import load_captured_model_list
from imbue.chat.harnesses.antigravity.testing import refuse_to_type
from imbue.chat.harnesses.antigravity.testing import write_agent_model_list
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import validate_model_pick
from imbue.chat.harnesses.session import SendOutcome
from imbue.chat.harnesses.session import SessionDeps


@pytest.mark.parametrize(
    ("model_id", "effort", "expected_command"),
    [
        ("gemini-4-hydrogen", "low", "/model gemini-4-hydrogen-low"),
        ("gemini-4-hydrogen", "xhigh", "/model gemini-4-hydrogen-xhigh"),
        # A bare base slug starts the model at agy's default effort.
        ("gemini-4-hydrogen", None, "/model gemini-4-hydrogen"),
        ("claude-sonnet-4-6", None, "/model claude-sonnet-4-6"),
    ],
)
def test_model_command_names_the_model_at_its_effort(model_id: str, effort: str | None, expected_command: str) -> None:
    assert model_command(ModelIdentity(model_id=model_id, effort=effort, fast=False)) == expected_command


def _agent_info(tmp_path: Path) -> AgentInfo:
    agent_info = build_agent_info(tmp_path)
    drop_tracker(agent_info.id)
    return agent_info


def _held_command(agent_info: AgentInfo) -> str | None:
    tracker = get_tracker(agent_info.id, agent_info.agent_state_dir / OUTBOX_FILENAME, "")
    return tracker.model_command()


class _CountingFetch:
    """A fetch that answers one snapshot, counting its calls and signalling each one."""

    def __init__(self, snapshot: AgyModelListSnapshot) -> None:
        self.snapshot = snapshot
        self.calls = 0
        self.called = threading.Event()

    def __call__(self, home_dir: Path) -> AgyModelListSnapshot:
        self.calls += 1
        self.called.set()
        return self.snapshot


def _agent_model_list(agent_info: AgentInfo, fetch: _CountingFetch) -> AgyModelList:
    return AgyModelList.build(get_agent_agy_home(agent_info.agent_state_dir), fetch)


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


def test_the_picker_offers_what_the_agents_own_agy_lists(tmp_path: Path) -> None:
    """The picker's entries are the agent's account's, fetched through its agy home -- nothing written down here."""
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    fetch = _CountingFetch(captured)

    offered = AntigravityModelResolver.build(agent_info, _agent_model_list(agent_info, fetch)).list_offered_options()

    assert offered == agy_model_list_to_options(captured)


def test_an_account_is_asked_through_its_own_folder(tmp_path: Path) -> None:
    """The switch dialog asks about an account no agent runs on yet: its folder is the HOME agy is run as."""
    captured = load_captured_model_list("starter_plan")
    fetch = _CountingFetch(captured)
    asked: list[Path] = []

    def model_list_for_home(home_dir: Path) -> AgyModelList:
        asked.append(home_dir)
        return AgyModelList.build(home_dir, fetch)

    options = AntigravityModelResolver.list_account_options(tmp_path / "account", model_list_for_home)

    assert asked == [tmp_path / "account"]
    assert options == agy_model_list_to_options(captured)


def _session(agent_info: AgentInfo, model_list: AgyModelList) -> AntigravityHarnessSession:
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
        model_list,
    )


def _record_model_state(agent_info: AgentInfo, state: dict[str, str]) -> None:
    agent_info.agent_state_dir.mkdir(parents=True, exist_ok=True)
    (agent_info.agent_state_dir / "model_state.json").write_text(json.dumps(state))


def test_a_listed_model_matches_without_a_fetch(tmp_path: Path) -> None:
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    _record_model_state(agent_info, {"model": "Gemini 4 Hydrogen", "effort": "medium"})
    fetch = _CountingFetch(captured)

    options = _session(agent_info, _agent_model_list(agent_info, fetch)).switch_options()

    assert options == agy_model_list_to_options(captured)
    assert fetch.calls == 0


def test_an_unlisted_live_model_is_rendered_and_fetched_for_once(tmp_path: Path) -> None:
    """The agent runs a model the kept list does not name -- its agy downloaded a newer list, or Google
    moved its default. The chip still shows it, and a fetch is started for it, once, however many
    recomputes read it before that fetch lands or if the model never shows up in one."""
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    _record_model_state(agent_info, {"model": "Gemini 4 Neon", "effort": "medium"})
    fetch = _CountingFetch(captured)
    session = _session(agent_info, _agent_model_list(agent_info, fetch))

    options = session.switch_options()
    assert fetch.called.wait(timeout=10)
    session.switch_options()

    matched = match_option(ModelIdentity(model_id="Gemini 4 Neon", effort="medium", fast=False), options)
    assert matched is not None
    assert (matched.label, [effort.level for effort in matched.efforts], matched.in_picker) == (
        "Gemini 4 Neon",
        ["medium"],
        False,
    )
    assert fetch.calls == 1


def test_a_carried_pick_of_an_unlisted_model_types_nothing(tmp_path: Path) -> None:
    """A rebind carries the chat's model, which can be one the list does not name. The restarted agent
    still reports it, so the pick validates against its derived option, but its id is a display
    name `/model` does not take, and the agent is already on it."""
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    _record_model_state(agent_info, {"model": "Gemini 4 Neon", "effort": "medium"})
    validate_model_pick(
        _session(agent_info, _agent_model_list(agent_info, _CountingFetch(captured))).switch_options(),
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
    fetch = _CountingFetch(load_captured_model_list("starter_plan"))
    session = _session(agent_info, _agent_model_list(agent_info, fetch))

    session.ensure_live()
    assert fetch.calls == 0

    get_agent_agy_home(agent_info.agent_state_dir).mkdir(parents=True)
    session.ensure_live()
    assert fetch.called.wait(timeout=10)
    session.ensure_live()
    assert fetch.calls == 1


def test_an_agent_coming_up_with_a_kept_list_leaves_it_to_the_picker(tmp_path: Path) -> None:
    """A server restart must not set every agy chat's agy fetching at once; the kept lists stand until used."""
    agent_info = _agent_info(tmp_path)
    captured = load_captured_model_list("starter_plan")
    write_agent_model_list(agent_info, captured)
    fetch = _CountingFetch(captured)

    _session(agent_info, _agent_model_list(agent_info, fetch)).ensure_live()

    assert fetch.calls == 0
