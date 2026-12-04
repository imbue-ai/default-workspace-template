"""The public API of ``ai_integration.ai``, ``data_types`` and ``errors``, and the ``claude_p`` names the skill re-exports, keep everything they were frozen with."""

import enum
import inspect
from collections.abc import Callable, Mapping, Sequence
from types import ModuleType
from typing import Final, NamedTuple

import pytest

import ai_integration.ai
import ai_integration.claude_p
import ai_integration.data_types
import ai_integration.errors

# Apps the template never sees call this API, so it only grows.

_POSITIONAL: Final = "POSITIONAL_OR_KEYWORD"
_KEYWORD: Final = "KEYWORD_ONLY"
_POSITIONAL_KINDS: Final = frozenset({"POSITIONAL_ONLY", _POSITIONAL})
_COLLECTING_KINDS: Final = frozenset({"VAR_POSITIONAL", "VAR_KEYWORD"})


class _Parameter(NamedTuple):
    name: str
    kind: str
    has_default: bool


def _p(name: str, kind: str, has_default: bool = False) -> _Parameter:
    return _Parameter(name, kind, has_default)


# Modules whose public functions and classes are all frozen; ai_integration.claude_p freezes only the names the skill re-exports.
_FULLY_FROZEN_MODULES: Final = (
    ai_integration.ai,
    ai_integration.data_types,
    ai_integration.errors,
)

# The parameters of each public function, and of each public model's or dataclass's constructor, in order.
_FROZEN_SIGNATURES: Final[Mapping[ModuleType, Mapping[str, tuple[_Parameter, ...]]]] = {
    ai_integration.ai: {
        "complete": (
            _p("prompt", _POSITIONAL),
            _p("system", _KEYWORD),
            _p("model", _KEYWORD, True),
            _p("account", _KEYWORD, True),
            _p("provider", _KEYWORD, True),
            _p("timeout_seconds", _KEYWORD, True),
        ),
        "run_task": (
            _p("prompt", _POSITIONAL),
            _p("instructions", _KEYWORD, True),
            _p("model", _KEYWORD, True),
            _p("account", _KEYWORD, True),
            _p("provider", _KEYWORD, True),
            _p("cwd", _KEYWORD, True),
            _p("timeout_seconds", _KEYWORD, True),
        ),
        "list_accounts": (),
        "list_providers": (),
        "pin_anthropic_key": (_p("account", _POSITIONAL, True),),
    },
    ai_integration.data_types: {
        "AIAccountListing": (
            _p("account_id", _KEYWORD),
            _p("lane", _KEYWORD),
            _p("label", _KEYWORD),
            _p("is_supported", _KEYWORD),
            _p("is_default", _KEYWORD),
            _p("billing", _KEYWORD),
        ),
        "AIProviderListing": (
            _p("provider", _KEYWORD),
            _p("label", _KEYWORD),
            _p("account_id", _KEYWORD),
            _p("billing", _KEYWORD),
            _p("is_default", _KEYWORD),
        ),
        "AIUsage": (
            _p("input_tokens", _KEYWORD),
            _p("output_tokens", _KEYWORD),
            _p("cache_read_tokens", _KEYWORD, True),
            _p("cache_write_tokens", _KEYWORD, True),
        ),
        "AIResult": (
            _p("text", _KEYWORD),
            _p("provider", _KEYWORD),
            _p("account_id", _KEYWORD),
            _p("model", _KEYWORD),
            _p("usage", _KEYWORD),
            _p("billing", _KEYWORD),
            _p("cost_usd", _KEYWORD),
            _p("raw", _KEYWORD),
        ),
    },
    ai_integration.claude_p: {
        "claude_p_completion": (
            _p("prompt", _POSITIONAL),
            _p("system", _KEYWORD),
            _p("model", _KEYWORD, True),
            _p("strip_mngr_agent_vars", _KEYWORD, True),
            _p("account_dir", _KEYWORD, True),
            _p("timeout_seconds", _KEYWORD, True),
            _p("is_prompt_text_outside_argv", _KEYWORD, True),
            _p("max_thinking_tokens", _KEYWORD, True),
        ),
        "claude_p_task": (
            _p("prompt", _POSITIONAL),
            _p("system", _KEYWORD, True),
            _p("append_system", _KEYWORD, True),
            _p("model", _KEYWORD, True),
            _p("permission_mode", _KEYWORD, True),
            _p("strip_mngr_agent_vars", _KEYWORD, True),
            _p("account_dir", _KEYWORD, True),
            _p("api_credentials", _KEYWORD, True),
            _p("cwd", _KEYWORD, True),
            _p("timeout_seconds", _KEYWORD, True),
            _p("is_prompt_text_outside_argv", _KEYWORD, True),
        ),
        "read_workspace_ai_credentials": (
            _p("snapshot_path", _POSITIONAL, True),
            _p("account_dir", _KEYWORD, True),
        ),
        "write_anthropic_env_snapshot": (
            _p("snapshot_path", _POSITIONAL, True),
            _p("account_dir", _KEYWORD, True),
        ),
        "ClaudeResult": (
            _p("text", _POSITIONAL),
            _p("cost_usd", _POSITIONAL),
            _p("usage", _POSITIONAL),
            _p("raw", _POSITIONAL),
        ),
        "Usage": (
            _p("input_tokens", _POSITIONAL),
            _p("output_tokens", _POSITIONAL),
            _p("cache_read_tokens", _POSITIONAL, True),
            _p("cache_write_tokens", _POSITIONAL, True),
        ),
        "WorkspaceAICredentials": (
            _p("api_key", _POSITIONAL),
            _p("base_url", _POSITIONAL),
            _p("oauth_token", _POSITIONAL),
        ),
    },
}

# Each public enum's members and their values, which callers pass as strings.
_FROZEN_ENUMS: Final[Mapping[ModuleType, Mapping[str, Mapping[str, str]]]] = {
    ai_integration.data_types: {
        "AIProvider": {
            "ANTHROPIC": "anthropic",
            "OPENAI": "openai",
            "GOOGLE": "google",
            "OPENCODE_GO": "opencode-go",
            "OPENROUTER": "openrouter",
            "API_KEY": "api-key",
        },
        "AIBilling": {"SUBSCRIPTION": "subscription", "API_KEY": "api_key"},
    },
}

# Each public error's bases, which a caller's except clause may name.
_FROZEN_ERRORS: Final[Mapping[ModuleType, Mapping[str, frozenset[str]]]] = {
    ai_integration.errors: {
        "AICallError": frozenset({"Exception"}),
        "NoUsableAccountError": frozenset({"AICallError"}),
        "UnsupportedProviderError": frozenset({"AICallError"}),
        "AccountAndProviderBothNamedError": frozenset({"AICallError", "ValueError"}),
        "EmptySystemPromptError": frozenset({"AICallError", "ValueError"}),
        "ModelRequiredError": frozenset({"AICallError"}),
        "ProviderCallError": frozenset({"AICallError"}),
        "ProviderTimeoutError": frozenset({"AICallError", "TimeoutError"}),
    },
    ai_integration.claude_p: {
        "ClaudeCLIError": frozenset({"RuntimeError"}),
        "ClaudeCLITimeoutError": frozenset({"ClaudeCLIError", "RuntimeError"}),
    },
}


def _entries[T](
    frozen: Mapping[ModuleType, Mapping[str, T]],
) -> list[tuple[ModuleType, str, T]]:
    return [
        (module, name, value)
        for module, by_name in frozen.items()
        for name, value in by_name.items()
    ]


def _ids[T](entries: Sequence[tuple[ModuleType, str, T]]) -> list[str]:
    return [f"{module.__name__}.{name}" for module, name, _ in entries]


def _parameters_of(callee: Callable[..., object]) -> tuple[_Parameter, ...]:
    return tuple(
        _Parameter(
            parameter.name,
            parameter.kind.name,
            parameter.default is not inspect.Parameter.empty,
        )
        for parameter in inspect.signature(callee).parameters.values()
    )


def _breaking_changes(
    frozen: Sequence[_Parameter], live: Sequence[_Parameter]
) -> list[str]:
    """What in ``live`` would break a caller written against ``frozen``."""
    live_by_name = {parameter.name: parameter for parameter in live}
    frozen_names = {parameter.name for parameter in frozen}
    problems: list[str] = []
    for parameter in frozen:
        current = live_by_name.get(parameter.name)
        if current is None:
            problems.append(f"{parameter.name} was removed or renamed")
        elif current.kind != parameter.kind:
            problems.append(f"{parameter.name} was {parameter.kind}, is {current.kind}")
        elif parameter.has_default and not current.has_default:
            problems.append(f"{parameter.name} lost its default")
    problems.extend(
        f"{parameter.name} is new and has no default"
        for parameter in live
        if parameter.name not in frozen_names
        and not parameter.has_default
        and parameter.kind not in _COLLECTING_KINDS
    )
    frozen_positional = [p.name for p in frozen if p.kind in _POSITIONAL_KINDS]
    live_positional = [p.name for p in live if p.kind in _POSITIONAL_KINDS]
    if live_positional[: len(frozen_positional)] != frozen_positional:
        problems.append(
            f"the positional parameters were {frozen_positional}, are {live_positional}"
        )
    return problems


_SIGNATURE_ENTRIES: Final = _entries(_FROZEN_SIGNATURES)


@pytest.mark.parametrize(
    ("module", "name", "frozen"), _SIGNATURE_ENTRIES, ids=_ids(_SIGNATURE_ENTRIES)
)
def test_a_frozen_function_or_class_still_takes_every_call_it_took(
    module: ModuleType, name: str, frozen: tuple[_Parameter, ...]
) -> None:
    callee = getattr(module, name, None)

    assert inspect.isfunction(callee) or inspect.isclass(callee), f"{name} is gone"
    assert _breaking_changes(frozen, _parameters_of(callee)) == []


def _public_definitions(module: ModuleType) -> set[str]:
    return {
        name
        for name, value in vars(module).items()
        if not name.startswith("_")
        and (inspect.isfunction(value) or inspect.isclass(value))
        and value.__module__ == module.__name__
    }


def _frozen_names(module: ModuleType) -> set[str]:
    return {
        *_FROZEN_SIGNATURES.get(module, {}),
        *_FROZEN_ENUMS.get(module, {}),
        *_FROZEN_ERRORS.get(module, {}),
    }


@pytest.mark.parametrize(
    "module", _FULLY_FROZEN_MODULES, ids=[m.__name__ for m in _FULLY_FROZEN_MODULES]
)
def test_every_public_function_and_class_of_a_fully_frozen_module_is_frozen(
    module: ModuleType,
) -> None:
    assert sorted(_public_definitions(module) - _frozen_names(module)) == []


_ENUM_ENTRIES: Final = _entries(_FROZEN_ENUMS)


@pytest.mark.parametrize(
    ("module", "name", "members"), _ENUM_ENTRIES, ids=_ids(_ENUM_ENTRIES)
)
def test_a_frozen_enum_keeps_every_member_and_its_value(
    module: ModuleType, name: str, members: Mapping[str, str]
) -> None:
    values = getattr(module, name, None)

    assert inspect.isclass(values) and issubclass(values, enum.Enum), f"{name} is gone"
    live = {member.name: member.value for member in values}
    assert {
        member: live.get(member)
        for member, value in members.items()
        if live.get(member) != value
    } == {}


_ERROR_ENTRIES: Final = _entries(_FROZEN_ERRORS)


@pytest.mark.parametrize(
    ("module", "name", "bases"), _ERROR_ENTRIES, ids=_ids(_ERROR_ENTRIES)
)
def test_a_frozen_error_is_still_caught_by_every_base_it_had(
    module: ModuleType, name: str, bases: frozenset[str]
) -> None:
    error = getattr(module, name, None)

    assert inspect.isclass(error) and issubclass(error, BaseException), (
        f"{name} is gone"
    )
    assert sorted(bases - {ancestor.__name__ for ancestor in error.__mro__}) == []


def _as_frozen(text: str, *, size: int, label: str = "") -> None: ...


def _with_a_new_optional_parameter(
    text: str, *, size: int, label: str = "", extra: int = 0
) -> None: ...


def _with_a_new_positional_parameter_after_the_frozen_ones(
    text: str, more: str = "", *, size: int, label: str = ""
) -> None: ...


def _without_label(text: str, *, size: int) -> None: ...


def _with_size_renamed(text: str, *, count: int, label: str = "") -> None: ...


def _with_a_new_required_parameter(
    text: str, *, size: int, label: str = "", extra: int
) -> None: ...


def _with_label_required(text: str, *, size: int, label: str) -> None: ...


def _with_text_keyword_only(*, text: str, size: int, label: str = "") -> None: ...


def _with_a_parameter_put_before_text(
    first: str = "", text: str = "", *, size: int, label: str = ""
) -> None: ...


@pytest.mark.parametrize(
    ("live", "expected"),
    [
        (_as_frozen, []),
        (_with_a_new_optional_parameter, []),
        (_with_a_new_positional_parameter_after_the_frozen_ones, []),
        (_without_label, ["label was removed or renamed"]),
        (
            _with_size_renamed,
            ["size was removed or renamed", "count is new and has no default"],
        ),
        (_with_a_new_required_parameter, ["extra is new and has no default"]),
        (_with_label_required, ["label lost its default"]),
        (
            _with_text_keyword_only,
            [
                "text was POSITIONAL_OR_KEYWORD, is KEYWORD_ONLY",
                "the positional parameters were ['text'], are []",
            ],
        ),
        (
            _with_a_parameter_put_before_text,
            ["the positional parameters were ['text'], are ['first', 'text']"],
        ),
    ],
)
def test_the_rule_passes_an_addition_and_fails_a_change_that_breaks_a_caller(
    live: Callable[..., None], expected: list[str]
) -> None:
    assert (
        _breaking_changes(_parameters_of(_as_frozen), _parameters_of(live)) == expected
    )
