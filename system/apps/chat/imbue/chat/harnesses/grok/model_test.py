"""Unit tests for grok's model bar: its catalog, its reconcile from mngr's model_state.json, and its switch."""

import json
import tomllib
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.harnesses.grok.model import BINARY_DEFAULT_MODELS_PATH
from imbue.chat.harnesses.grok.model import GROK_CATALOG
from imbue.chat.harnesses.grok.model import build_catalog_options
from imbue.chat.harnesses.grok.testing import ScriptedGrokAgent
from imbue.chat.harnesses.grok.testing import build_agent_info
from imbue.chat.harnesses.grok.testing import record_model_state
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.model import resolve_model_choice
from imbue.chat.harnesses.model import validate_model_pick
from imbue.chat.harnesses.registry import build_resolver
from imbue.chat.harnesses.registry import get_catalog
from imbue.chat.harnesses.registry import get_model_state_path
from imbue.chat.harnesses.registry import list_account_options


def _binary_models() -> list[dict[str, Any]]:
    return json.loads(BINARY_DEFAULT_MODELS_PATH.read_text())["models"]


def _unused_send(_line: str) -> bool:
    raise AssertionError("grok's only typist is its outbox")


def _agent(tmp_path: Path) -> ScriptedGrokAgent:
    return ScriptedGrokAgent.build(tmp_path / "agent-1")


def test_the_catalog_is_the_built_in_model_set_of_the_pinned_grok() -> None:
    assert get_catalog(HarnessType.GROK) == GROK_CATALOG
    assert [(option.id, option.label) for option in GROK_CATALOG.options] == [
        (model["id"], model["name"]) for model in _binary_models()
    ]
    for option, model in zip(GROK_CATALOG.options, _binary_models(), strict=True):
        assert [effort["value"] for effort in model["reasoning_efforts"] if effort.get("default")] == [
            option.default_effort
        ]
        assert option.supports_fast is False
        assert option.in_picker is True


def test_the_catalog_document_is_the_one_of_the_grok_version_the_workspace_pins() -> None:
    settings = tomllib.loads((Path(__file__).parents[7] / ".mngr" / "settings.toml").read_text())
    pinned_version = settings["agent_types"]["grok"]["version"]

    documents = sorted(path.name for path in BINARY_DEFAULT_MODELS_PATH.parent.glob("binary_default_models_v*.json"))

    assert documents == [BINARY_DEFAULT_MODELS_PATH.name]
    assert BINARY_DEFAULT_MODELS_PATH.name == f"binary_default_models_v{pinned_version.replace('.', '_')}.json"


def test_the_catalog_offers_each_models_efforts_lowest_first() -> None:
    assert [(option.id, tuple(choice.level for choice in option.efforts)) for option in GROK_CATALOG.options] == [
        ("grok-4.6", ("low", "medium", "high", "xhigh")),
        ("grok-4.5", ("low", "medium", "high")),
    ]


def test_a_model_the_document_declares_no_efforts_for_has_no_effort_axis() -> None:
    (option,) = build_catalog_options({"models": [{"id": "grok-fast", "model": "grok-fast", "name": "Grok Fast"}]})

    assert (option.efforts, option.default_effort) == ((), None)


def test_a_pick_may_leave_the_effort_unnamed_to_run_at_the_models_default() -> None:
    assert validate_model_pick(GROK_CATALOG.options, "grok-4.5", None, False).id == "grok-4.5"


@pytest.mark.parametrize(
    ("model_id", "effort", "expected_option_id"),
    [
        pytest.param("grok-4.6", "xhigh", "grok-4.6", id="listed_model_at_a_listed_effort"),
        pytest.param("grok-4.5", "low", "grok-4.5", id="other_listed_model"),
        pytest.param("grok-4.5", "xhigh", None, id="an_effort_the_model_lacks"),
        pytest.param("grok-4.7", "high", None, id="a_model_the_binary_does_not_list"),
    ],
)
def test_the_bar_reconciles_from_the_model_state_mngrs_status_line_writes(
    tmp_path: Path, model_id: str, effort: str, expected_option_id: str | None
) -> None:
    record_model_state(tmp_path, model_id, effort)

    identity = read_model_identity(get_model_state_path(HarnessType.GROK, tmp_path))

    assert identity == ModelIdentity(model_id=model_id, effort=effort, fast=False)
    matched = resolve_model_choice(identity, GROK_CATALOG.options).matched
    assert (matched.id if matched is not None else None) == expected_option_id


def test_a_live_model_the_catalog_does_not_list_is_shown_with_its_one_effort_and_not_offered(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    session = agent.session()

    record_model_state(agent.state_dir, "grok-4.6", "high")
    assert session.switch_options() == GROK_CATALOG.options
    record_model_state(agent.state_dir, "grok-4.7", "high")
    *listed, derived = session.switch_options()

    assert tuple(listed) == GROK_CATALOG.options
    assert (derived.id, derived.label, derived.in_picker) == ("grok-4.7", "grok-4.7", False)
    assert [choice.level for choice in derived.efforts] == ["high"]
    assert (
        resolve_model_choice(
            ModelIdentity(model_id="grok-4.7", effort="high", fast=False), session.switch_options()
        ).matched
        == derived
    )


def test_a_switch_is_typed_by_the_outbox_one_command_per_changed_axis_model_first(tmp_path: Path) -> None:
    agent = _agent(tmp_path)
    resolver = build_resolver(build_agent_info(agent.state_dir))

    result = resolver.switch(
        ModelIdentity(model_id="grok-4.5", effort="low", fast=False),
        frozenset({ModelAxis.EFFORT, ModelAxis.MODEL, ModelAxis.FAST}),
        _unused_send,
    )
    agent.outbox().flush_automatically()

    assert result.ok is True
    assert agent.typed == ["/model grok-4.5", "/effort low"]
    assert agent.queued() == []


@pytest.mark.parametrize(
    ("identity", "axes"),
    [
        pytest.param(ModelIdentity(model_id="grok-4.6", effort=None, fast=False), {ModelAxis.EFFORT}, id="no_effort"),
        pytest.param(ModelIdentity(model_id="grok-4.6", effort="low", fast=False), {ModelAxis.FAST}, id="fast_only"),
        pytest.param(ModelIdentity(model_id="grok-4.6", effort="low", fast=False), set(), id="no_axis"),
    ],
)
def test_a_switch_holds_nothing_for_an_axis_grok_cannot_change(
    tmp_path: Path, identity: ModelIdentity, axes: set[ModelAxis]
) -> None:
    agent = _agent(tmp_path)
    resolver = build_resolver(build_agent_info(agent.state_dir))

    assert resolver.switch(identity, frozenset(axes), _unused_send).ok is True

    assert agent.outbox().has_control_commands() is False


def test_a_grok_agent_and_a_grok_account_are_offered_the_whole_catalog(tmp_path: Path) -> None:
    resolver = build_resolver(build_agent_info(tmp_path))

    assert resolver.list_offered_models() is None
    assert resolver.list_offered_options() is None
    assert list_account_options(HarnessType.GROK, tmp_path / "account") is None


def test_a_live_model_matches_its_option_at_each_of_its_efforts() -> None:
    for option in GROK_CATALOG.options:
        for choice in option.efforts:
            identity = ModelIdentity(model_id=option.id, effort=choice.level, fast=False)
            assert match_option(identity, GROK_CATALOG.options) == option
