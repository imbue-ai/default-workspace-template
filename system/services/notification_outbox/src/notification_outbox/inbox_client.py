"""The client of the workspace's inbox app: its v1 sender routes, found by name on every attempt, and what each
answer means for the outbox entry it carried (the app's README, "What a sender does with each answer")."""

import json
import time
from abc import ABC
from abc import abstractmethod
from collections.abc import Callable
from collections.abc import Mapping
from enum import auto
from typing import Final

import httpx
from loguru import logger
from pydantic import ConfigDict
from pydantic import Field

from imbue.app_sdk.apps import resolve_app_url
from imbue.app_sdk.errors import AppNotRegisteredError
from imbue.app_sdk.errors import ShellUnreachableError
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

INBOX_APP_NAME: Final[str] = "inbox"
_SENDER_ROUTES_PREFIX: Final[str] = "/api/notifications/v1/"
# The app is on loopback, so one that takes longer than this to answer is not serving.
POST_TIMEOUT_SECONDS: Final[float] = 5.0
# A post always gets this long, however much of its deadline finding the app took.
_MIN_POST_TIMEOUT_SECONDS: Final[float] = 1.0
# A built-in app registers itself only once its program has started, which on a new workspace's first boot or after
# a template update can come well after this service's start: until then a missing app is one not yet registered.
BOOT_GRACE_SECONDS: Final[float] = 5 * 60.0
_REFUSED_STATUSES: Final[frozenset[int]] = frozenset({400, 413, 422})
_CAP_REACHED_STATUS: Final[int] = 429
_NO_INBOX_STATUS: Final[int] = 404
_FORBIDDEN_STATUS: Final[int] = 403
# What the app answers a sender's call that carries an identity header: one that came through a proxy.
_IN_WORKSPACE_ONLY_CODE: Final[str] = "IN_WORKSPACE_ONLY"
_JSON_HEADERS: Final[Mapping[str, str]] = {"Content-Type": "application/json"}


class InboxOperation(LowerCaseStrEnum):
    """A sender route of the inbox app, by the last segment of its path."""

    ENTRIES = auto()
    CHAT_READS = "chat-reads"


class InboxAnswer(UpperCaseStrEnum):
    """What the inbox app's answer to one request means for the entry it carried."""

    ACCEPTED = auto()
    REFUSED = auto()
    CAP_REACHED = auto()
    NO_INBOX = auto()
    UNREACHABLE = auto()
    RETRY = auto()


class InboxReply(FrozenModel):
    """The inbox app's answer to one request, and the status it came with, which the outbox logs."""

    answer: InboxAnswer = Field(description="What the answer means for the entry the request carried")
    status: int | None = Field(description="The HTTP status; None when no HTTP answer came")


class InboxClientInterface(MutableModel, ABC):
    """Posts an outbox entry's body to one of the inbox app's sender routes."""

    @abstractmethod
    def post(self, operation: InboxOperation, body: Mapping[str, object], deadline_seconds: float) -> InboxReply:
        """POST ``body`` to the inbox app's ``operation``, finding the app and waiting for its answer within
        ``deadline_seconds`` as far as it can; never raises."""


def _resolve_inbox_url() -> str:
    """The inbox app's URL; raises AppNotRegisteredError or ShellUnreachableError."""
    return resolve_app_url(INBOX_APP_NAME)


class HttpInboxClient(InboxClientInterface):
    """Finds the inbox app through the shell's inventory on every attempt, since a user's change may move it, and
    posts to it over loopback."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid", frozen=False)

    resolve_url: Callable[[], str] = Field(
        default=_resolve_inbox_url, frozen=True, description="Finds the inbox app's URL; a test's stand-in otherwise"
    )
    transport: httpx.BaseTransport | None = Field(
        default=None, frozen=True, description="A test's stand-in for the network; the real one when None"
    )
    monotonic: Callable[[], float] = Field(
        default=time.monotonic, frozen=True, description="The monotonic clock; a test's clock otherwise"
    )
    started_at: float = Field(frozen=True, description="The monotonic time the client was built at")

    def post(self, operation: InboxOperation, body: Mapping[str, object], deadline_seconds: float) -> InboxReply:
        attempt_started_at = self.monotonic()
        try:
            content = _encoded_json(body)
        # A lone surrogate (UnicodeEncodeError) or a number JSON cannot carry: no request could ever carry the body.
        except ValueError as e:
            logger.warning(
                "Refused to post {} to the inbox app, since its body cannot be encoded as JSON ({})",
                operation.value,
                type(e).__name__,
            )
            return InboxReply(answer=InboxAnswer.REFUSED, status=None)
        try:
            url = self.resolve_url()
        except AppNotRegisteredError:
            if self.monotonic() - self.started_at < BOOT_GRACE_SECONDS:
                logger.debug("Found no app named {} yet, which may still be registering", INBOX_APP_NAME)
                return InboxReply(answer=InboxAnswer.UNREACHABLE, status=None)
            logger.debug("Found no app named {} in the workspace, so it has no inbox", INBOX_APP_NAME)
            return InboxReply(answer=InboxAnswer.NO_INBOX, status=None)
        except ShellUnreachableError as e:
            logger.debug("Failed to reach the workspace shell to find the inbox app ({})", type(e).__name__)
            return InboxReply(answer=InboxAnswer.UNREACHABLE, status=None)
        seconds_left = deadline_seconds - (self.monotonic() - attempt_started_at)
        timeout = max(_MIN_POST_TIMEOUT_SECONDS, min(POST_TIMEOUT_SECONDS, seconds_left))
        # The app is on loopback: a proxy in the environment would carry the call to the app as one from outside,
        # which it refuses.
        with httpx.Client(transport=self.transport, timeout=timeout, trust_env=False) as client:
            try:
                response = client.post(
                    f"{url}{_SENDER_ROUTES_PREFIX}{operation.value}", content=content, headers=_JSON_HEADERS
                )
            # A refused or reset connection, one dropped mid-answer, or a timeout: the app is down, restarting or was
            # cut off.
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as e:
                logger.debug("Failed to reach the inbox app for {} ({})", operation.value, type(e).__name__)
                return InboxReply(answer=InboxAnswer.UNREACHABLE, status=None)
            # Any other failure: a body that cannot be decoded, an inventory URL of a scheme the client does not speak,
            # or one that is no URL, which is refused before any request, outside ``HTTPError``.
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                logger.debug("Failed to post {} to the inbox app ({})", operation.value, type(e).__name__)
                return InboxReply(answer=InboxAnswer.RETRY, status=None)
        if response.status_code == _FORBIDDEN_STATUS and _refusal_code(response) == _IN_WORKSPACE_ONLY_CODE:
            logger.warning(
                "The inbox app refused {} with 403 {}, as it refuses a call that came through a proxy, so the outbox "
                "takes the workspace as having no inbox",
                operation.value,
                _IN_WORKSPACE_ONLY_CODE,
            )
            return InboxReply(answer=InboxAnswer.NO_INBOX, status=response.status_code)
        return InboxReply(answer=answer_for_status(operation, response.status_code), status=response.status_code)


@pure
def _encoded_json(body: Mapping[str, object]) -> bytes:
    """``body`` as strict JSON in UTF-8; raises ValueError for a lone surrogate or a number JSON cannot carry."""
    return json.dumps(dict(body), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _refusal_code(response: httpx.Response) -> str | None:
    """The ``code`` of a refusal's ``{"detail", "code"}``, or None when its body names none."""
    try:
        answer = response.json()
    except ValueError:
        return None
    code = answer.get("code") if isinstance(answer, dict) else None
    return code if isinstance(code, str) else None


@pure
def answer_for_status(operation: InboxOperation, status: int) -> InboxAnswer:
    """What a status means for the entry the request carried. A 429 is the daily cap only for an add, and a 5xx is an
    app that is failing, which is waited out as one that is down; any other status the contract does not name is
    retried for the entry alone."""
    if status == 200:
        return InboxAnswer.ACCEPTED
    elif status in _REFUSED_STATUSES:
        return InboxAnswer.REFUSED
    elif status == _CAP_REACHED_STATUS and operation is InboxOperation.ENTRIES:
        return InboxAnswer.CAP_REACHED
    elif status == _NO_INBOX_STATUS:
        return InboxAnswer.NO_INBOX
    elif status >= 500:
        return InboxAnswer.UNREACHABLE
    else:
        return InboxAnswer.RETRY
