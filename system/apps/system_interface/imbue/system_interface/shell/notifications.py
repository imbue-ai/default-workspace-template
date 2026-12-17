"""The owner's calls to the workspace's inbox, carried to the inbox app.

The workspace's notifications are kept by the app registered under the name ``inbox``, which serves them under
``/api/notifications/<version>/<operation>`` on its own origin. That app admits a request from no other site, so a
client outside the workspace cannot call it itself. The shell's workspace route takes the owner's call and carries
it there over loopback as it came: the method, the version and the operation, the query string, the body, and the
identity header, which the app reads to decide whether the caller is the owner. The shell knows nothing of what the
inbox serves: which versions and operations there are is the app's to answer.
"""

from collections.abc import Sequence
from typing import Any
from typing import Final
from urllib.parse import quote

import httpx
from loguru import logger
from pydantic import Field

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.errors import ShellError

# The name the inbox app registers under, by which senders inside the workspace find it too.
INBOX_APP_NAME: Final[str] = "inbox"
INBOX_PATH_PREFIX: Final[str] = "/api/notifications"
# An app that is not listening refuses at once, and one that does not take the connection this fast has hung.
INBOX_CONNECT_TIMEOUT_SECONDS: Final[float] = 5.0
# The inbox answers from what it holds; a call that takes longer has hung, and ends well within a client's poll.
INBOX_ANSWER_TIMEOUT_SECONDS: Final[float] = 10.0
_JSON_CONTENT_TYPE: Final[str] = "application/json"
NOT_AN_INBOX_ANSWER_DETAIL: Final[str] = "The inbox app answered something other than a JSON object."


class InboxNotRegisteredError(ShellError, LookupError):
    """No registered app is named ``inbox``: a template from before it, or one the user removed or renamed."""


class InboxServesNoSuchCallError(ShellError, LookupError):
    """The inbox app answered 404, whatever its body: it serves no such version or operation of its contract, or a
    user's change broke the route."""


class InboxUnavailableError(ShellError, RuntimeError):
    """The inbox app could not be asked: it is not running, did not answer in time, or answered something that is
    no JSON object."""


class InboxAnswer(FrozenModel):
    """What the inbox app answered a call carried to it."""

    status: int = Field(description="The HTTP status the inbox app answered under")
    body: dict[str, Any] = Field(description="The JSON object the inbox app answered")


@pure
def inbox_url(entries: Sequence[AppInventoryEntry], version: str, operation: str) -> str:
    """Where the call to ``operation`` of contract ``version`` goes: the registered URL of the app named ``inbox``,
    plus the path, each segment percent-encoded whole so it stays one segment. Raises ``InboxNotRegisteredError``
    when no registered app has the name."""
    for entry in entries:
        if str(entry.row.name) == INBOX_APP_NAME:
            segments = "/".join(_path_segment(segment) for segment in (version, operation))
            return f"{str(entry.row.url).rstrip('/')}{INBOX_PATH_PREFIX}/{segments}"
    raise InboxNotRegisteredError(f"No app of this workspace is named {INBOX_APP_NAME!r}.")


@pure
def _path_segment(value: str) -> str:
    segment = quote(value, safe="")
    # Whatever sends the request would take a dot segment out of the path, and its neighbour with it.
    if segment in (".", ".."):
        return segment.replace(".", "%2E")
    return segment


def pass_to_inbox(
    entries: Sequence[AppInventoryEntry],
    method: str,
    version: str,
    operation: str,
    # The query string as the request carried it, percent-encoded; empty for none.
    query_string: bytes,
    # The body as the request carried it; empty for none.
    body: bytes,
    # The identity header the request arrived with, passed on so the inbox app reads who is calling as the shell
    # did; None for a request no proxy stamped.
    identity_header: str | None,
    answer_timeout_seconds: float = INBOX_ANSWER_TIMEOUT_SECONDS,
) -> InboxAnswer:
    """Carry a call to the inbox app, and answer what it answered, under whatever status it answered.

    Raises ``InboxNotRegisteredError`` when no registered app is named ``inbox``, ``InboxServesNoSuchCallError``
    when that app answers 404, and ``InboxUnavailableError`` when it does not take the connection in time, does
    not answer in time, or answers something other than a 404 that is no JSON object.
    """
    url = httpx.URL(inbox_url(entries, version, operation))
    if query_string:
        url = url.copy_with(query=query_string)
    headers = {IDENTITY_HEADER: identity_header} if identity_header is not None else {}
    # Every body the inbox's contract takes is one JSON object.
    if body:
        headers["Content-Type"] = _JSON_CONTENT_TYPE
    try:
        response = httpx.request(
            method,
            url,
            content=body or None,
            headers=headers,
            timeout=httpx.Timeout(answer_timeout_seconds, connect=INBOX_CONNECT_TIMEOUT_SECONDS),
        )
    except httpx.HTTPError as e:
        logger.warning("Could not reach the inbox at {}: {}", url, e)
        raise InboxUnavailableError("The inbox app is not running, or did not answer.") from e
    # Read before the body, which for a route a user's change broke may be any page at all.
    if response.status_code == httpx.codes.NOT_FOUND:
        raise InboxServesNoSuchCallError("The workspace's inbox serves no such version or operation of its contract.")
    try:
        parsed: Any = response.json()
    except ValueError as e:
        logger.warning("The inbox at {} answered {} with no JSON", url, response.status_code)
        raise InboxUnavailableError(NOT_AN_INBOX_ANSWER_DETAIL) from e
    if not isinstance(parsed, dict):
        logger.warning("The inbox at {} answered {} with no JSON object", url, response.status_code)
        raise InboxUnavailableError(NOT_AN_INBOX_ANSWER_DETAIL)
    return InboxAnswer(status=response.status_code, body=parsed)
