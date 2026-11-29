"""A message for one of the workspace's chats, passed to the app that holds the chats.

The chats are one of the workspace's apps', which names the path that takes a message for one of them in its
manifest (``chat_message_path``). That app admits a request from no other site, so a client outside the workspace
cannot call the path itself. The shell's workspace route takes the message from the owner's client and passes it
there over loopback, and the app delivers it to whichever agent is taking the chat's messages, once for each message
id however often it is sent. What the app answers is what the route answers. The shell names no app: it asks
whichever registered app declares the path.
"""

from collections.abc import Sequence
from typing import Any
from typing import Final

import httpx
from loguru import logger
from pydantic import Field
from workspace_layout.identity import IDENTITY_HEADER

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.errors import ChatAppUnavailableError

# The chat app answers once the agent's harness has taken the text, which can take a while for a chat whose agent
# has to be started first. A send cut off here may still be delivered, and one sent again under the same message id
# is not delivered twice.
CHAT_MESSAGE_TIMEOUT_SECONDS: Final[float] = 120.0
# An app that is not listening refuses at once, and one that does not take the connection this fast has hung.
_CHAT_MESSAGE_CONNECT_TIMEOUT_SECONDS: Final[float] = 5.0
# What a caller is told of an answer that is no answer to a message, whichever part of it shows that.
NOT_AN_ANSWER_DETAIL: Final[str] = "The chat app answered something other than an answer to a message."


class ChatAppAnswer(FrozenModel):
    """What the chat app answered a message passed on to it."""

    status: int = Field(description="The HTTP status the chat app answered under")
    body: dict[str, Any] = Field(description="The JSON object the chat app answered")


@pure
def chat_message_url(entries: Sequence[AppInventoryEntry], chat_id: str) -> str:
    """Where a message for the chat ``chat_id`` is sent: the registered URL of the first app that declares the
    path, plus the path for that chat. Raises ``ChatAppUnavailableError`` when no registered app declares one, which
    is a workspace whose chat app has not registered yet."""
    for entry in entries:
        if entry.row.chat_message_path is not None:
            return f"{str(entry.row.url).rstrip('/')}{entry.row.chat_message_path.for_chat(chat_id)}"
    raise ChatAppUnavailableError("No app of this workspace takes a message for a chat yet.")


def pass_message_to_chat(
    entries: Sequence[AppInventoryEntry],
    chat_id: str,
    message: str,
    message_id: str,
    # The identity header the request arrived with, passed on so the chat app reads who sent the message as the
    # shell did; None for a request no proxy stamped.
    identity_header: str | None,
) -> ChatAppAnswer:
    """Send ``message`` to the chat ``chat_id`` through the chat app, and answer what the chat app answered.

    Raises ``ChatAppUnavailableError`` when no registered app takes such a message, or the one that does is not
    running, does not answer in time, or answers something that is no JSON object.
    """
    url = chat_message_url(entries, chat_id)
    headers = {IDENTITY_HEADER: identity_header} if identity_header is not None else {}
    try:
        response = httpx.post(
            url,
            json={"message": message, "message_id": message_id},
            headers=headers,
            timeout=httpx.Timeout(CHAT_MESSAGE_TIMEOUT_SECONDS, connect=_CHAT_MESSAGE_CONNECT_TIMEOUT_SECONDS),
        )
    except httpx.HTTPError as e:
        logger.warning("Could not reach the chat app's send route at {}: {}", url, e)
        raise ChatAppUnavailableError("The chat app is not running, or did not answer.") from e
    try:
        body: Any = response.json()
    except ValueError as e:
        logger.warning("The chat app's send route at {} answered {} with no JSON", url, response.status_code)
        raise ChatAppUnavailableError(NOT_AN_ANSWER_DETAIL) from e
    if not isinstance(body, dict):
        logger.warning("The chat app's send route at {} answered {} with no JSON object", url, response.status_code)
        raise ChatAppUnavailableError(NOT_AN_ANSWER_DETAIL)
    return ChatAppAnswer(status=response.status_code, body=body)
