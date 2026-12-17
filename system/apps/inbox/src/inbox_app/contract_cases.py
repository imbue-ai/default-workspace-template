"""Replaying the inbox's contract cases (``contract/v1/cases.json``) against anything that answers the contract.

The cases are sequences of calls, each with the status and the members of the answer it must get. A replay takes a
function that sends one call and answers what came back, so the same cases check the app called directly, the app
called through the shell's workspace route, and the fakes the sender and the clients test against.

This module imports nothing else from ``inbox_app``, so a test outside the inbox package (the shell's, which has
the inbox app as a dev dependency) imports it without the rest of the app, and another repository can mirror it.

The file's format:

- ``side``: a ``sender`` call goes to the app directly with no identity header, always; an ``owner`` call goes to the
  app directly or through the shell's route, as the replay's caller decides.
- ``identity``: ``none``, ``owner``, ``visitor`` or ``visiting_agent``: the ``X-Imbue-Identity`` header the call
  carries (none for ``none``).
- ``version``: the contract version in the path, ``v1`` when absent; ``operation``: the path's last segment.
- ``query``, ``body``: the query's members and the JSON body; ``"${name}"`` anywhere in either is replaced with what
  an earlier call captured under that name.
- ``status`` and ``answer``: the status and the members of the answer to match, each exactly or by form with a
  placeholder (``"<time>"``, ``"<cursor>"``, ``"<any>"``). Every object, at any depth, is matched by the members the
  case names, so a member a later revision of the version adds breaks no case; a list is matched whole, item by item.
- ``capture``: names a member of the answer (a dotted path, list items by index) to keep under a name.
- ``through_shell``: a ``status`` and an ``answer`` that replace the call's own when it goes through the shell.
- A sequence's ``settings`` are the app's ``settings.toml`` for that sequence, which starts on an empty inbox.
"""

import json
import re
from collections.abc import Callable
from collections.abc import Mapping
from enum import auto
from pathlib import Path
from typing import Any
from typing import Final

from pydantic import ConfigDict
from pydantic import Field
from pydantic import model_validator
from pydantic_core import PydanticCustomError

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import RequestIdentity
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel

TIME_PLACEHOLDER: Final[str] = "<time>"
CURSOR_PLACEHOLDER: Final[str] = "<cursor>"
ANY_PLACEHOLDER: Final[str] = "<any>"
DEFAULT_VERSION: Final[str] = "v1"
NOTIFICATIONS_PATH_PREFIX: Final[str] = "/api/notifications"

_ANSWERED_TIME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z"
)
_CAPTURE_REFERENCE_PATTERN: Final[re.Pattern[str]] = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


class CallSide(LowerCaseStrEnum):
    """Who makes a call: a program inside the workspace, or one of the owner's clients."""

    SENDER = auto()
    OWNER = auto()


class CallIdentity(LowerCaseStrEnum):
    """Whom the call's identity header vouches for."""

    NONE = auto()
    OWNER = auto()
    VISITOR = auto()
    VISITING_AGENT = auto()


class HttpMethod(UpperCaseStrEnum):
    GET = auto()
    POST = auto()


# The header a proxy stamps for each identity a case names; none for a call made inside the workspace.
IDENTITY_HEADER_VALUE_BY_IDENTITY: Final[Mapping[CallIdentity, str | None]] = {
    CallIdentity.NONE: None,
    CallIdentity.OWNER: RequestIdentity(owner=True).model_dump_json(include={"owner"}),
    CallIdentity.VISITOR: RequestIdentity(
        owner=False, user_id="user-visitor-1", email="visitor@example.com"
    ).model_dump_json(include={"owner", "user_id", "email"}),
    CallIdentity.VISITING_AGENT: RequestIdentity(
        owner=False, agent_id="grant-1", agent_name="Visiting agent", granter="owner@example.com"
    ).model_dump_json(include={"owner", "agent_id", "agent_name", "granter"}),
}


class ExpectedAnswer(FrozenModel):
    """A status, and the members of the answer to match."""

    model_config = ConfigDict(extra="forbid")

    status: int = Field(description="The HTTP status the call must be answered under")
    answer: dict[str, Any] = Field(default_factory=dict, description="The members to match, by value or by form")


class ContractCall(FrozenModel):
    """One call of a sequence, and what it must be answered."""

    model_config = ConfigDict(extra="forbid")

    side: CallSide = Field(description="Who makes the call")
    identity: CallIdentity = Field(default=CallIdentity.NONE, description="Whom the identity header vouches for")
    method: HttpMethod = Field(description="The HTTP method")
    version: str = Field(default=DEFAULT_VERSION, description="The contract version in the path")
    operation: str = Field(description="The path's last segment")
    query: dict[str, str] = Field(default_factory=dict, description="The query's members")
    body: Any = Field(default=None, description="The JSON body, or null for none")
    status: int = Field(description="The status the call must be answered under")
    answer: dict[str, Any] = Field(default_factory=dict, description="The members of the answer to match")
    capture: dict[str, str] = Field(default_factory=dict, description="Names to keep, each a dotted answer path")
    through_shell: ExpectedAnswer | None = Field(
        default=None, description="What replaces status and answer when the call goes through the shell"
    )

    @model_validator(mode="after")
    def _check_sender_sends_no_header(self) -> "ContractCall":
        if self.side is CallSide.SENDER and self.identity is not CallIdentity.NONE:
            raise PydanticCustomError("sender_identity", "a sender call never carries an identity header")
        return self

    def expected(self, is_through_shell: bool) -> ExpectedAnswer:
        """What the call must be answered, called directly or (an owner call only) through the shell."""
        if is_through_shell and self.side is CallSide.OWNER and self.through_shell is not None:
            return self.through_shell
        return ExpectedAnswer(status=self.status, answer=self.answer)


class ContractSequence(FrozenModel):
    """Calls replayed in order on an empty inbox."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="What the sequence shows")
    settings: dict[str, int | float] = Field(default_factory=dict, description="The app's settings.toml")
    calls: tuple[ContractCall, ...] = Field(description="The calls, in order")


class ContractCases(FrozenModel):
    """The whole cases file."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(description="What the file is and who replays it")
    version: str = Field(description="The contract version the cases are of")
    sequences: tuple[ContractSequence, ...] = Field(description="The sequences")


class ContractRequest(FrozenModel):
    """One call as sent: what a send function needs to make it, directly or through the shell."""

    side: CallSide = Field(description="Who makes the call")
    method: HttpMethod = Field(description="The HTTP method")
    version: str = Field(description="The contract version in the path")
    operation: str = Field(description="The path's last segment")
    query: dict[str, str] = Field(description="The query's members")
    # The body as sent, written by json.dumps with its defaults, so every replay sends the same bytes.
    body_text: str | None = Field(description="The JSON body as text, or None for none")
    identity_header: str | None = Field(description="The X-Imbue-Identity header's value, or None for none")

    @property
    def app_path(self) -> str:
        """The path on the inbox app."""
        return f"{NOTIFICATIONS_PATH_PREFIX}/{self.version}/{self.operation}"

    @property
    def headers(self) -> dict[str, str]:
        """The headers to send beside the body's content type."""
        return {} if self.identity_header is None else {IDENTITY_HEADER: self.identity_header}


class ContractAnswer(FrozenModel):
    """What came back: the status, and the body read as JSON (None when it is not JSON)."""

    status: int = Field(description="The HTTP status")
    body: Any = Field(description="The body read as JSON, or None when it is not JSON")


class ContractMismatchError(Exception):
    """A call was answered other than its case says."""


def load_contract_cases(path: Path) -> ContractCases:
    return ContractCases.model_validate_json(path.read_text(encoding="utf-8"))


def format_settings_toml(settings: Mapping[str, int | float]) -> str:
    """A sequence's settings as the app's ``settings.toml``; every setting is a number."""
    return "".join(f"{name} = {json.dumps(value)}\n" for name, value in settings.items())


def replay_sequence(
    sequence: ContractSequence, send: Callable[[ContractRequest], ContractAnswer], is_through_shell: bool
) -> None:
    """Send each call of ``sequence`` in order and check what it is answered. Raises ContractMismatchError at the
    first call answered otherwise. ``is_through_shell`` says whether ``send`` takes owner calls through the shell."""
    captured: dict[str, Any] = {}
    for index, call in enumerate(sequence.calls):
        body = _substitute(call.body, captured)
        request = ContractRequest(
            side=call.side,
            method=call.method,
            version=call.version,
            operation=call.operation,
            query={name: str(_substitute(value, captured)) for name, value in call.query.items()},
            body_text=None if body is None else json.dumps(body),
            identity_header=IDENTITY_HEADER_VALUE_BY_IDENTITY[call.identity],
        )
        answer = send(request)
        expected = call.expected(is_through_shell)
        where = f"{sequence.name!r}, call {index} ({call.method} {request.app_path})"
        if answer.status != expected.status:
            raise ContractMismatchError(
                f"{where}: answered {answer.status}, not {expected.status}: {_shorten(answer.body)}"
            )
        if expected.answer and not isinstance(answer.body, dict):
            raise ContractMismatchError(f"{where}: answered no JSON object: {_shorten(answer.body)}")
        for member, expected_value in expected.answer.items():
            if member not in answer.body:
                raise ContractMismatchError(f"{where}: the answer has no {member!r}: {_shorten(answer.body)}")
            if not _matches(expected_value, answer.body[member]):
                raise ContractMismatchError(
                    f"{where}: {member!r} is {_shorten(answer.body[member])}, not {_shorten(expected_value)}"
                )
        for name, dotted_path in call.capture.items():
            captured[name] = _member_at(answer.body, dotted_path, where)


def _matches(expected: Any, actual: Any) -> bool:
    if expected == ANY_PLACEHOLDER:
        return True
    if expected == TIME_PLACEHOLDER:
        return isinstance(actual, str) and _ANSWERED_TIME_PATTERN.fullmatch(actual) is not None
    if expected == CURSOR_PLACEHOLDER:
        # Cursors are opaque: a client only sends one back and compares them for equality.
        return isinstance(actual, str) and actual != ""
    if isinstance(expected, dict):
        # The members the case names; a member the app gained in a later revision of the version is not one.
        return isinstance(actual, dict) and all(
            key in actual and _matches(value, actual[key]) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(_matches(item, actual_item) for item, actual_item in zip(expected, actual, strict=True))
        )
    # Exact, and of the same type, so true never matches 1.
    return type(expected) is type(actual) and expected == actual


def _substitute(value: Any, captured: Mapping[str, Any]) -> Any:
    """``value`` with each ``"${name}"`` replaced by what was captured under ``name``: a string that is only the
    reference takes the captured value as it is, and one that holds it among other text takes it as text."""
    if isinstance(value, str):
        whole = _CAPTURE_REFERENCE_PATTERN.fullmatch(value)
        if whole is not None:
            return _captured_value(captured, whole.group(1))
        return _CAPTURE_REFERENCE_PATTERN.sub(lambda match: str(_captured_value(captured, match.group(1))), value)
    if isinstance(value, dict):
        return {key: _substitute(item, captured) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, captured) for item in value]
    return value


def _captured_value(captured: Mapping[str, Any], name: str) -> Any:
    if name not in captured:
        raise ContractMismatchError(f"no earlier call captured {name!r}")
    return captured[name]


def _member_at(body: Any, dotted_path: str, where: str) -> Any:
    value = body
    for part in dotted_path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise ContractMismatchError(f"{where}: the answer has nothing at {dotted_path!r} to capture")
    return value


def _shorten(value: Any) -> str:
    text = json.dumps(value)
    return text if len(text) <= 300 else f"{text[:300]}..."
