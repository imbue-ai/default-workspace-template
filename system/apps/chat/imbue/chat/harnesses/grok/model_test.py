"""Unit tests for grok's model bar: the model list grok caches for an agent or an account, the catalog that stands in
for it, its reconcile from mngr's model_state.json, and its switch."""

import json
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from imbue.chat.harnesses.grok.account_models import GrokAccountProbeError
from imbue.chat.harnesses.grok.model import BINARY_DEFAULT_MODELS_PATH
from imbue.chat.harnesses.grok.model import GROK_CATALOG
from imbue.chat.harnesses.grok.model import GrokModelResolver
from imbue.chat.harnesses.grok.model import build_catalog_options
from imbue.chat.harnesses.grok.model import build_listed_model_options
from imbue.chat.harnesses.grok.testing import ScriptedGrokAgent
from imbue.chat.harnesses.grok.testing import build_agent_info
from imbue.chat.harnesses.grok.testing import read_models_cache_fixture
from imbue.chat.harnesses.grok.testing import record_model_state
from imbue.chat.harnesses.grok.testing import write_models_cache
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.model import ModelAxis
from imbue.chat.harnesses.model import ModelIdentity
from imbue.chat.harnesses.model import ModelOption
from imbue.chat.harnesses.model import PickerMode
from imbue.chat.harnesses.model import match_option
from imbue.chat.harnesses.model import read_model_identity
from imbue.chat.harnesses.model import resolve_model_choice
from imbue.chat.harnesses.model import validate_model_pick
from imbue.chat.harnesses.registry import build_resolver
from imbue.chat.harnesses.registry import get_catalog
from imbue.chat.harnesses.registry import get_model_state_path
from imbue.mngr_grok.grok_config import GROK_HOME_RELATIVE_PATH


def _binary_models() -> list[dict[str, Any]]:
    return json.loads(BINARY_DEFAULT_MODELS_PATH.read_text())["models"]


def _unused_send(_line: str) -> bool:
    raise AssertionError("grok's only typist is its outbox")


def _agent(tmp_path: Path) -> ScriptedGrokAgent:
    return ScriptedGrokAgent.build(tmp_path / "agent-1")


def _summary(option: ModelOption) -> tuple[str, str, tuple[str, ...], str | None, bool]:
    return (
        option.id,
        option.label,
        tuple(choice.level for choice in option.efforts),
        option.default_effort,
        option.in_picker,
    )


def _listed_options() -> tuple[ModelOption, ...]:
    return build_listed_model_options(read_models_cache_fixture())


def _listed_grok_options() -> tuple[ModelOption, ...]:
    """The two Grok models among the fixture's seven."""
    options_by_id = {option.id: option for option in _listed_options()}
    return (options_by_id["grok-4.7"], options_by_id["grok-4.6"])


def test_the_catalog_is_the_built_in_model_set_of_the_pinned_grok_behind_a_per_agent_picker() -> None:
    assert get_catalog(HarnessType.GROK) == GROK_CATALOG
    assert GROK_CATALOG.picker_mode == PickerMode.DYNAMIC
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


def test_the_cached_list_gives_each_model_its_label_the_efforts_effort_takes_and_its_default_effort() -> None:
    assert [_summary(option) for option in _listed_options()] == [
        ("default", "Auto", (), None, True),
        ("grok-4.7", "Grok 4.7", ("low", "medium", "high", "xhigh"), "high", True),
        ("grok-4.6", "Grok 4.6", ("low", "medium", "high", "xhigh"), "high", True),
        ("composer-2.5", "Composer 2.5", (), None, True),
        ("claude-opus-5", "Claude Opus 5", ("low", "medium", "high", "xhigh", "max"), "high", True),
        ("gpt-5.5", "GPT-5.5", ("none", "low", "medium", "high", "xhigh"), "medium", False),
        ("gemini-3.1-pro", "Gemini 3.1 Pro", (), None, True),
    ]
    assert all(option.supports_fast is False for option in _listed_options())


@pytest.mark.parametrize(
    "models_cache",
    [
        pytest.param({}, id="no_list"),
        pytest.param({"models": [{"name": "grok-4.7", "clientDisplayName": "Grok 4.7"}]}, id="a_list_not_a_map"),
        pytest.param({"models": {"0000": {"id": "grok-4.7", "name": "Grok 4.7"}}}, id="another_entry_shape"),
    ],
)
def test_a_document_not_in_the_cursor_list_shape_lists_no_model(models_cache: dict[str, Any]) -> None:
    assert build_listed_model_options(models_cache) == ()


def test_an_entry_not_in_the_cursor_list_shape_is_skipped() -> None:
    models_cache = read_models_cache_fixture()
    models_cache["models"]["0001"] = {"name": 7}

    assert [option.id for option in build_listed_model_options(models_cache)] == [
        "default",
        "grok-4.6",
        "composer-2.5",
        "claude-opus-5",
        "gpt-5.5",
        "gemini-3.1-pro",
    ]


def test_an_agent_is_offered_the_grok_models_its_grok_cached_and_the_catalog_until_there_are_some(
    tmp_path: Path,
) -> None:
    agent = _agent(tmp_path)
    resolver = GrokModelResolver.build(build_agent_info(agent.state_dir))
    session = agent.session()
    assert resolver.list_offered_options() == GROK_CATALOG.options
    assert session.switch_options() == GROK_CATALOG.options

    write_models_cache(agent.state_dir / GROK_HOME_RELATIVE_PATH, read_models_cache_fixture())
    record_model_state(agent.state_dir, "grok-4.7", "low")

    assert resolver.list_offered_options() == _listed_grok_options()
    assert session.switch_options() == _listed_grok_options()
    matched = resolve_model_choice(
        ModelIdentity(model_id="grok-4.7", effort="low", fast=False), session.switch_options()
    )
    assert matched.matched is not None and matched.matched.in_picker is True
    assert validate_model_pick(resolver.list_offered_options(), "grok-4.7", "xhigh", False).label == "Grok 4.7"


def _probe_leaving(models_cache: dict[str, Any] | None, seen: list[Path]) -> Callable[[Path], None]:
    def probe(account_dir: Path) -> None:
        seen.append(account_dir)
        if models_cache is not None:
            write_models_cache(account_dir, models_cache)

    return probe


def _failing_probe(account_dir: Path) -> None:
    raise GrokAccountProbeError("grok models could not run: grok not found")


def test_an_account_is_offered_the_grok_models_of_the_list_grok_models_leaves_in_its_folder(tmp_path: Path) -> None:
    seen: list[Path] = []

    options = GrokModelResolver.list_account_options(tmp_path, probe=_probe_leaving(read_models_cache_fixture(), seen))

    assert seen == [tmp_path]
    assert options == _listed_grok_options()


def test_an_account_whose_grok_models_fails_is_offered_the_grok_models_of_the_list_it_last_left(
    tmp_path: Path,
) -> None:
    write_models_cache(tmp_path, read_models_cache_fixture())

    assert GrokModelResolver.list_account_options(tmp_path, probe=_failing_probe) == _listed_grok_options()


@pytest.mark.parametrize(
    "probe",
    [
        pytest.param(_probe_leaving(None, []), id="signed_out_grok_lists_nothing"),
        pytest.param(_failing_probe, id="grok_could_not_run"),
    ],
)
def test_an_account_with_no_list_is_offered_the_catalog(tmp_path: Path, probe: Callable[[Path], None]) -> None:
    assert GrokModelResolver.list_account_options(tmp_path, probe=probe) == GROK_CATALOG.options


def test_a_live_model_the_agents_list_does_not_hold_is_shown_with_its_one_effort_and_not_offered(
    tmp_path: Path,
) -> None:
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


def test_a_live_model_the_list_holds_that_is_not_a_grok_model_is_shown_with_its_one_effort_and_not_offered(
    tmp_path: Path,
) -> None:
    agent = _agent(tmp_path)
    write_models_cache(agent.state_dir / GROK_HOME_RELATIVE_PATH, read_models_cache_fixture())
    record_model_state(agent.state_dir, "claude-opus-5", "max")

    *offered, derived = agent.session().switch_options()

    assert tuple(offered) == _listed_grok_options()
    assert (derived.id, derived.label, derived.in_picker) == ("claude-opus-5", "claude-opus-5", False)
    assert [choice.level for choice in derived.efforts] == ["max"]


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


def test_a_live_model_matches_its_option_at_each_of_its_efforts() -> None:
    for option in GROK_CATALOG.options:
        for choice in option.efforts:
            identity = ModelIdentity(model_id=option.id, effort=choice.level, fast=False)
            assert match_option(identity, GROK_CATALOG.options) == option
