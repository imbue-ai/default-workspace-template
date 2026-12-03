"""Who asked for a change (the Changes spec, section 4, "Who asked"): looked up, never typed by the agent.

The chat the agent runs in is ``MINDS_CHAT_ID``. The requester is the sender of the most recent message in that
chat before the commit. The chat app keeps who sent each message; its events route serves the chat's messages with
the sender stamped (``author``, ``author_name``; a message with no stamp is the owner's), which is the full answer.
When the chat app cannot be reached, the chat's ``authors.jsonl`` is read instead: it holds a line for each send a
proxy vouched for, so the most recent line before the commit stands in for the most recent message.

An agent can name someone who asked earlier; the name is matched against that chat's record and refused when it is
not there or two people share it.
"""

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

import httpx
from imbue.app_sdk.apps import resolve_app_url
from imbue.app_sdk.errors import AppNotRegisteredError, ShellUnreachableError
from imbue.imbue_common.event_envelope import parse_iso_timestamp
from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import Field

from user_changes.errors import RequesterLookupError
from user_changes.notes import OWNER_KEY, Requester, owner_requester

CHATS_DATA_PATH: Final[str] = "data/.apps/chat/chats"
AUTHORS_FILENAME: Final[str] = "authors.jsonl"
_EVENTS_LIMIT: Final[int] = 400
_REQUEST_TIMEOUT_SECONDS: Final[float] = 5.0
_OWNER_WORDS: Final[frozenset[str]] = frozenset({"owner", "you", "me", "the owner"})


class ChatMessage(FrozenModel):
    """One message sent in the chat, with its sender; ``author`` None for the owner."""

    sent_at: datetime = Field(description="When it was sent")
    author: str | None = Field(
        description="The sender's participant key; None for the owner"
    )
    author_name: str | None = Field(description="The sender's display name")


def _messages_from_events(events: Sequence[dict[str, object]]) -> list[ChatMessage]:
    messages: list[ChatMessage] = []
    for event in events:
        if event.get("type") != "user_message":
            continue
        sent_at = parse_iso_timestamp(str(event.get("timestamp", "")))
        if sent_at is None:
            continue
        author = event.get("author")
        author_name = event.get("author_name")
        messages.append(
            ChatMessage(
                sent_at=sent_at,
                author=str(author) if author else None,
                author_name=str(author_name) if author_name else None,
            )
        )
    return messages


def messages_from_chat_app(chat_id: str) -> list[ChatMessage] | None:
    """The chat's recent messages as the chat app serves them; None when the chat app cannot be reached."""
    try:
        base_url = resolve_app_url("chat")
    except (AppNotRegisteredError, ShellUnreachableError) as e:
        logger.debug("The chat app could not be found: {}", e)
        return None
    try:
        response = httpx.get(
            f"{base_url}/api/chats/{chat_id}/events",
            params={"limit": _EVENTS_LIMIT},
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as e:
        logger.debug("The chat app did not answer: {}", e)
        return None
    if response.status_code != 200:
        logger.debug(
            "The chat app answered {} for chat {}", response.status_code, chat_id
        )
        return None
    body = response.json()
    events = body.get("events") if isinstance(body, dict) else None
    return _messages_from_events(events) if isinstance(events, list) else None


def read_author_lines(chats_dir: Path, chat_id: str) -> list[ChatMessage]:
    """The chat's ``authors.jsonl``, one entry per send a proxy vouched for."""
    path = chats_dir / chat_id / AUTHORS_FILENAME
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    messages: list[ChatMessage] = []
    for line in lines:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        sent_at = parse_iso_timestamp(str(data.get("timestamp", "")))
        if sent_at is None or not data.get("author"):
            continue
        author = str(data["author"])
        messages.append(
            ChatMessage(
                sent_at=sent_at,
                author=None if author == OWNER_KEY else author,
                author_name=str(data.get("display_name") or author),
            )
        )
    return messages


def _as_requester(message: ChatMessage, owner_name: str) -> Requester:
    if message.author is None:
        return owner_requester(owner_name)
    return Requester(id=message.author, name=message.author_name or message.author)


def latest_requester(
    messages: Sequence[ChatMessage], before: datetime, owner_name: str
) -> Requester:
    """The sender of the most recent message at or before ``before``; the owner when there is none."""
    earlier = [message for message in messages if message.sent_at <= before]
    if not earlier:
        return owner_requester(owner_name)
    return _as_requester(max(earlier, key=lambda message: message.sent_at), owner_name)


def requester_by_name(
    messages: Sequence[ChatMessage], name: str, owner_name: str
) -> Requester:
    """The person in the chat's record called ``name``; RequesterLookupError for nobody or more than one person."""
    wanted = name.strip().casefold()
    if wanted in _OWNER_WORDS or wanted == owner_name.casefold():
        return owner_requester(owner_name)
    keys = {
        message.author: message
        for message in messages
        if message.author is not None
        and (message.author_name or "").strip().casefold() == wanted
    }
    if not keys:
        known = sorted(
            {message.author_name for message in messages if message.author_name}
        )
        raise RequesterLookupError(
            f"Nobody called {name!r} has written in this chat. People who have: {', '.join(known) or 'only the owner'}."
        )
    if len(keys) > 1:
        raise RequesterLookupError(
            f"More than one person called {name!r} has written in this chat; leave it out."
        )
    return _as_requester(next(iter(keys.values())), owner_name)


def look_up_requester(
    chat_id: str | None,
    chats_dir: Path,
    commit_time: datetime,
    asked_by: str | None,
    owner_name: str,
) -> Requester:
    """Who asked for a change committed at ``commit_time`` in chat ``chat_id``; the owner when there is no chat."""
    if not chat_id:
        if asked_by:
            return requester_by_name([], asked_by, owner_name)
        return owner_requester(owner_name)
    messages = messages_from_chat_app(chat_id)
    if messages is None:
        messages = read_author_lines(chats_dir, chat_id)
    if asked_by:
        record = [*messages, *read_author_lines(chats_dir, chat_id)]
        return requester_by_name(record, asked_by, owner_name)
    return latest_requester(messages, commit_time.astimezone(timezone.utc), owner_name)
