"""The public API of ``model_calls.ai``, ``model_calls.data_types`` and ``model_calls.errors`` keeps everything it was frozen with."""

import enum
import inspect
from collections.abc import Callable, Mapping, Sequence
from types import ModuleType
from typing import Final, NamedTuple

import pydantic
import pytest

import model_calls.ai
import model_calls.data_types
import model_calls.errors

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


# Each public function's parameters, in order.
_FROZEN_FUNCTIONS: Final[Mapping[ModuleType, Mapping[str, tuple[_Parameter, ...]]]] = {
    model_calls.ai: {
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
        "resolve_anthropic_pin_account": (
            _p("account", _POSITIONAL),
            _p("root", _POSITIONAL),
        ),
        "pin_anthropic_key_of_account": (
            _p("account", _POSITIONAL),
            _p("anthropic_snapshot_path", _KEYWORD),
        ),
        "complete_on_account": (
            _p("prompt", _POSITIONAL),
            _p("system", _KEYWORD),
            _p("model", _KEYWORD),
            _p("account", _KEYWORD),
            _p("credential", _KEYWORD),
            _p("timeout_seconds", _KEYWORD),
            _p("litellm_caller", _KEYWORD),
        ),
        "run_task_on_account": (
            _p("prompt", _POSITIONAL),
            _p("instructions", _KEYWORD),
            _p("model", _KEYWORD),
            _p("account", _KEYWORD),
            _p("credential", _KEYWORD),
            _p("working_dir", _KEYWORD),
            _p("timeout_seconds", _KEYWORD),
        ),
        "ai_result_from_claude": (
            _p("result", _POSITIONAL),
            _p("account", _KEYWORD),
            _p("model", _KEYWORD),
            _p("billing", _KEYWORD),
        ),
        "ai_result_from_codex": (
            _p("outcome", _POSITIONAL),
            _p("account", _KEYWORD),
            _p("model", _KEYWORD),
            _p("billing", _KEYWORD),
        ),
        "ai_result_from_pi": (
            _p("outcome", _POSITIONAL),
            _p("account", _KEYWORD),
            _p("model", _KEYWORD),
            _p("billing", _KEYWORD),
        ),
        "ai_result_from_agy": (
            _p("outcome", _POSITIONAL),
            _p("account", _KEYWORD),
            _p("model", _KEYWORD),
            _p("billing", _KEYWORD),
        ),
    },
}

# Each public pydantic model's fields.
_FROZEN_MODELS: Final[Mapping[ModuleType, Mapping[str, frozenset[str]]]] = {
    model_calls.data_types: {
        "AIAccount": frozenset({"account_id", "provider", "account_dir", "label"}),
        "AIAccountListing": frozenset(
            {"account_id", "lane", "label", "is_supported", "is_default", "billing"}
        ),
        "AIProviderListing": frozenset(
            {"provider", "label", "account_id", "billing", "is_default"}
        ),
        "AICredential": frozenset(
            {"kind", "billing", "api_key", "api_base", "pi_provider_id"}
        ),
        "AIUsage": frozenset(
            {"input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"}
        ),
        "AIResult": frozenset(
            {
                "text",
                "provider",
                "account_id",
                "model",
                "usage",
                "billing",
                "cost_usd",
                "raw",
            }
        ),
        "CodexExecOutcome": frozenset({"text", "usage", "events"}),
        "PiRunOutcome": frozenset({"text", "usage", "cost_usd", "events"}),
        "AgyRunOutcome": frozenset({"text", "usage", "envelope"}),
        "LiteLLMRequest": frozenset(
            {"model", "system", "prompt", "api_key", "api_base", "timeout_seconds"}
        ),
        "LiteLLMReply": frozenset({"text", "usage", "cost_usd", "raw"}),
    },
}

# Each public enum's members and their values, which callers pass as strings.
_FROZEN_ENUMS: Final[Mapping[ModuleType, Mapping[str, Mapping[str, str]]]] = {
    model_calls.data_types: {
        "AIProvider": {
            "ANTHROPIC": "anthropic",
            "OPENAI": "openai",
            "GOOGLE": "google",
            "OPENCODE_GO": "opencode-go",
            "OPENROUTER": "openrouter",
            "API_KEY": "api-key",
        },
        "AIBilling": {"SUBSCRIPTION": "subscription", "API_KEY": "api_key"},
        "AICredentialKind": {
            "ANTHROPIC_API_KEY": "anthropic_api_key",
            "ANTHROPIC_SIGN_IN": "anthropic_sign_in",
            "OPENAI_API_KEY": "openai_api_key",
            "OPENAI_SIGN_IN": "openai_sign_in",
            "GOOGLE_SIGN_IN": "google_sign_in",
            "PI_KEY": "pi_key",
        },
        "CodexSandboxMode": {
            "READ_ONLY": "read-only",
            "WORKSPACE_WRITE": "workspace-write",
            "DANGER_FULL_ACCESS": "danger-full-access",
        },
    },
}

# Each public error's bases, which a caller's except clause may name.
_FROZEN_ERRORS: Final[Mapping[ModuleType, Mapping[str, frozenset[str]]]] = {
    model_calls.errors: {
        "AICallError": frozenset({"Exception"}),
        "NoUsableAccountError": frozenset({"AICallError"}),
        "UnsupportedProviderError": frozenset({"AICallError"}),
        "AccountAndProviderBothNamedError": frozenset({"AICallError", "ValueError"}),
        "EmptySystemPromptError": frozenset({"AICallError", "ValueError"}),
        "ModelRequiredError": frozenset({"AICallError"}),
        "ProviderCallError": frozenset({"AICallError"}),
        "ProviderTimeoutError": frozenset({"AICallError", "TimeoutError"}),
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


def _parameters_of(function: Callable[..., object]) -> tuple[_Parameter, ...]:
    return tuple(
        _Parameter(
            parameter.name,
            parameter.kind.name,
            parameter.default is not inspect.Parameter.empty,
        )
        for parameter in inspect.signature(function).parameters.values()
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


_FUNCTION_ENTRIES: Final = _entries(_FROZEN_FUNCTIONS)


@pytest.mark.parametrize(
    ("module", "name", "frozen"), _FUNCTION_ENTRIES, ids=_ids(_FUNCTION_ENTRIES)
)
def test_a_frozen_function_still_takes_every_call_it_took(
    module: ModuleType, name: str, frozen: tuple[_Parameter, ...]
) -> None:
    function = getattr(module, name, None)

    assert inspect.isfunction(function), f"{name} is gone"
    assert _breaking_changes(frozen, _parameters_of(function)) == []


_MODEL_ENTRIES: Final = _entries(_FROZEN_MODELS)


@pytest.mark.parametrize(
    ("module", "name", "fields"), _MODEL_ENTRIES, ids=_ids(_MODEL_ENTRIES)
)
def test_a_frozen_model_keeps_every_field(
    module: ModuleType, name: str, fields: frozenset[str]
) -> None:
    model = getattr(module, name, None)

    assert inspect.isclass(model) and issubclass(model, pydantic.BaseModel), (
        f"{name} is gone"
    )
    assert sorted(fields - set(model.model_fields)) == []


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
