"""What each person has seen of each chat: the chat list's done mark is a finished turn they have not seen.

A chat's turn has been seen by a person once they reach the chat after it finished: their input in a visible
page of it (a key or pointer press or a scroll, ``presence.py``), picking it in the chat list, or opening its
notification in the Imbue Studio app. A turn that ends while they are in the chat (their input in a visible page of
it within the presence window) is seen as it ends.
Being on screen is not seeing: a sleeping laptop's brief wakes show pages, focused, with nobody at them.

Kept per person (by participant key, the multiplayer spec section 4.1) in ``data/.apps/chat/seen/<key>.json``,
``{"version": 1, "since": <epoch seconds>, "seen_at_by_chat_id": {"<chat id>": <epoch seconds>}}``. ``since`` is
when the chat app first knew the person: a turn that finished before then is not theirs to have missed, so a person
new to the workspace, or an owner whose chat app predates this record, starts with no done marks. The owner's seeing
is written under the key their request carries and read under both of the owner's keys, as their mentions are.
"""

import json
import os
import threading
import time
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from uuid import uuid4

from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import ValidationError
from workspace_layout.errors import InvalidIdentityValueError
from workspace_layout.primitives import ParticipantKey

from imbue.chat.primitives import ChatId
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure

SEEN_DIRNAME: Final[str] = "seen"
SEEN_FILE_VERSION: Final[int] = 1


class SeenDocument(FrozenModel):
    """One person's ``seen/<key>.json``."""

    version: int = Field(description="The file format version")
    since: float = Field(description="Epoch seconds the chat app first knew the person; earlier turns count as seen")
    seen_at_by_chat_id: dict[str, float] = Field(
        description="By chat id, epoch seconds of the latest finished turn the person has seen"
    )


class Viewer(FrozenModel):
    """A person whose seeing of chats is recorded: the key it is written under, the keys it is read under (both of
    the owner's for the owner), and whether they are the workspace's owner, whose seeing also reads the Imbue Studio
    app's notifications."""

    key: ParticipantKey = Field(description="The participant key the request carries")
    read_keys: tuple[ParticipantKey, ...] = Field(
        min_length=1, description="Every key the person's seeing is kept under, ``key`` among them"
    )
    is_owner: bool = Field(description="Whether the person is the workspace's owner")


@pure
def is_turn_unseen(replied_at: float | None, document: SeenDocument | None, chat_id: ChatId) -> bool:
    """Whether the chat's latest finished turn (``replied_at``) is newer than both the person's baseline and the last
    turn of it they saw; a person the chat app does not know yet has seen everything."""
    if replied_at is None or document is None:
        return False
    seen_at = document.seen_at_by_chat_id.get(str(chat_id))
    return replied_at > max(document.since, seen_at if seen_at is not None else document.since)


@pure
def merged_document(documents: Sequence[SeenDocument]) -> SeenDocument | None:
    """One person's documents under all their keys read as one: the earliest baseline, and each chat's latest seen
    turn; None when there are none."""
    if not documents:
        return None
    seen_at_by_chat_id: dict[str, float] = {}
    for document in documents:
        for chat_id, seen_at in document.seen_at_by_chat_id.items():
            seen_at_by_chat_id[chat_id] = max(seen_at, seen_at_by_chat_id.get(chat_id, seen_at))
    return SeenDocument(
        version=SEEN_FILE_VERSION,
        since=min(document.since for document in documents),
        seen_at_by_chat_id=seen_at_by_chat_id,
    )


class SeenStore(MutableModel):
    """Each person's seen record, one small JSON file per participant key; ``root`` None keeps them in memory only."""

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    root: Path | None = Field(frozen=True, description="The ``seen`` directory, or None for memory only (tests)")
    clock: Callable[[], float] = Field(default=time.time, frozen=True, description="Wall-clock epoch seconds")
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _documents: dict[ParticipantKey, SeenDocument] = PrivateAttr(default_factory=dict)
    _is_loaded: bool = PrivateAttr(default=False)

    def know(self, key: ParticipantKey) -> None:
        """Start the person's record with today as its baseline, unless they have one."""
        with self._lock:
            self._load_locked()
            if key in self._documents:
                return
            self._write_locked(key, SeenDocument(version=SEEN_FILE_VERSION, since=self.clock(), seen_at_by_chat_id={}))

    def unseen_chat_ids(self, viewer: Viewer, replied_at_by_chat_id: Mapping[ChatId, float]) -> tuple[ChatId, ...]:
        """The chats whose latest finished turn the person has not seen, in chat id order."""
        with self._lock:
            document = self._merged_locked(viewer.read_keys)
        return tuple(
            chat_id
            for chat_id in sorted(replied_at_by_chat_id)
            if is_turn_unseen(replied_at_by_chat_id[chat_id], document, chat_id)
        )

    def note_seen(self, viewer: Viewer, chat_id: ChatId, replied_at: float | None) -> bool:
        """The person has seen the chat's latest finished turn, ``replied_at``: written under their own key when it is
        one they had not seen. Answers whether that changed what they have not seen."""
        if replied_at is None:
            return False
        with self._lock:
            if not is_turn_unseen(replied_at, self._merged_locked(viewer.read_keys), chat_id):
                return False
            own = self._documents.get(viewer.key)
            if own is None:
                own = SeenDocument(version=SEEN_FILE_VERSION, since=self.clock(), seen_at_by_chat_id={})
            self._write_locked(
                viewer.key,
                SeenDocument(
                    version=SEEN_FILE_VERSION,
                    since=own.since,
                    seen_at_by_chat_id={**own.seen_at_by_chat_id, str(chat_id): replied_at},
                ),
            )
            return True

    def forget_chat(self, chat_id: ChatId) -> None:
        """Drop every person's record of a destroyed chat."""
        with self._lock:
            self._load_locked()
            for key, document in list(self._documents.items()):
                if str(chat_id) not in document.seen_at_by_chat_id:
                    continue
                kept = {seen_id: at for seen_id, at in document.seen_at_by_chat_id.items() if seen_id != str(chat_id)}
                self._write_locked(
                    key, SeenDocument(version=SEEN_FILE_VERSION, since=document.since, seen_at_by_chat_id=kept)
                )

    def _merged_locked(self, keys: Sequence[ParticipantKey]) -> SeenDocument | None:
        self._load_locked()
        return merged_document([self._documents[key] for key in dict.fromkeys(keys) if key in self._documents])

    def _load_locked(self) -> None:
        if self._is_loaded:
            return
        self._is_loaded = True
        if self.root is None or not self.root.is_dir():
            return
        for path in sorted(self.root.glob("*.json")):
            try:
                key = ParticipantKey(path.stem)
                document = SeenDocument.model_validate(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, ValidationError, InvalidIdentityValueError) as e:
                logger.opt(exception=e).warning("Ignored an unreadable seen record at {}", path)
                continue
            if document.version != SEEN_FILE_VERSION:
                logger.warning("Ignored a seen record of version {} at {}", document.version, path)
                continue
            self._documents[key] = document

    def _write_locked(self, key: ParticipantKey, document: SeenDocument) -> None:
        self._documents[key] = document
        if self.root is None:
            return
        path = self.root / f"{key}.json"
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            temp_path = path.with_name(f"{path.name}.tmp-{uuid4().hex}")
            temp_path.write_text(document.model_dump_json(), encoding="utf-8")
            os.replace(temp_path, path)
        except OSError as e:
            logger.opt(exception=e).warning("Failed to write the seen record at {}", path)
