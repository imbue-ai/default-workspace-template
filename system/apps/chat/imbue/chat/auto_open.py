"""Surfacing a chat created from outside the workspace, once, where the user is.

A chat the Imbue Studio app starts -- the update run behind "Update now", the
help chat behind "Ask an agent" -- carries a label asking to be shown when it appears. The app
cannot show it itself: it is outside the workspace, and the user may not be looking yet. So the
chat app reacts to the label on a newly observed agent and asks the shell's ``show`` op
(desktop-interface contracts.md section 8) to put the chat root with the chat selected on the
screen of every connected client, on whatever desktop each client is on. It names no page to
repoint, so the shell raises a window already showing the chat, else points this app's pinned
window at it (pinned-taskbar-entries plan section 4.8; the pinned window is independent, so each
client's own view moves and nobody else's does), else opens a chat root window on it.

A chat is owed its window once, and a recurring chat again at each recurrence. The ledger keeps
on disk both the chats still owed a window and the ones already shown, so a restart of this app
(the update run itself restarts it) neither re-pops a window the user has since closed nor loses
one nobody was there to take: with no client connected the show is held and retried until a
client connects, for as long as the chat exists. Only a chat the ledger names as shown is left
to the saved layout -- along with the chats a workspace already had the first time this app kept
a ledger at all, which are adopted as shown rather than each popping a window.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from loguru import logger as _loguru_logger
from pydantic import Field
from pydantic import PrivateAttr
from workspace_layout.errors import ShellAnswerMalformedError
from workspace_layout.errors import ShellOpError
from workspace_layout.interfaces import ShellLayoutInterface
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import WindowPage
from workspace_layout.primitives import WindowPath

from imbue.chat.primitives import ChatId
from imbue.chat.shell_client import chat_show_args
from imbue.imbue_common.mutable_model import MutableModel

logger = _loguru_logger

# ``assist`` is the label the Imbue Studio app's help flow has always set; ``auto_open`` is the
# purpose-neutral form any spawner can set. The app sets both.
AUTO_OPEN_LABELS: Final[tuple[str, ...]] = ("auto_open", "assist")

# How often a held open is retried against the shell's client list while anything is pending.
# The shell has no hook for a client arriving, so a window opened later is found by asking.
FLUSH_INTERVAL_SECONDS: Final[float] = 3.0

# Beside the chat app's other per-workspace state (see ``message_stamps``), in its data directory.
LEDGER_FILENAME: Final[str] = "auto_opened_chats.json"

_DELIVERED_KEY: Final = "delivered"
_OWED_KEY: Final = "owed"

# The chat root: the chat list, beside whichever chat is selected.
CHAT_ROOT_PAGE: Final[WindowPage] = WindowPage("/")


def is_auto_open_labeled(labels: Mapping[str, str]) -> bool:
    return any(labels.get(label) == "true" for label in AUTO_OPEN_LABELS)


def chat_root_path(chat_id: ChatId) -> WindowPath:
    """The chat root's path with the chat selected (plan section 9.1): where the auto-opened window lands."""
    return WindowPath(f"{CHAT_ROOT_PAGE}?chat={chat_id}")


class AutoOpenLedger(MutableModel):
    """Which chats are owed their open and which have had it reach a client.

    A ``path`` of None keeps both sets in memory only (tests, and a boot with no workspace to
    persist into).
    """

    model_config = {"extra": "forbid", "frozen": False}

    path: Path | None = Field(description="Where the sets are kept, or None for memory only")
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _delivered: set[ChatId] = PrivateAttr(default_factory=set)
    _owed: set[ChatId] = PrivateAttr(default_factory=set)
    _is_history_known: bool = PrivateAttr(default=True)

    def model_post_init(self, context: object, /) -> None:
        self._delivered, self._owed, self._is_history_known = self._load()

    def _load(self) -> tuple[set[ChatId], set[ChatId], bool]:
        if self.path is None:
            # Nothing is kept here at all, so an empty set is the whole history rather than a lost one.
            return set(), set(), True
        if not self.path.exists():
            return set(), set(), False
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            logger.opt(exception=e).warning("Ignoring an unreadable auto-open ledger at {}", self.path)
            return set(), set(), False
        delivered = data.get(_DELIVERED_KEY) if isinstance(data, dict) else None
        owed = data.get(_OWED_KEY, []) if isinstance(data, dict) else None
        if not isinstance(delivered, list) or not isinstance(owed, list):
            logger.warning(
                "Ignoring an auto-open ledger of the wrong shape at {} (expected a JSON object with a "
                "'{}' list and an optional '{}' list, got {})",
                self.path,
                _DELIVERED_KEY,
                _OWED_KEY,
                type(data).__name__,
            )
            return set(), set(), False
        return {ChatId(str(chat_id)) for chat_id in delivered}, {ChatId(str(chat_id)) for chat_id in owed}, True

    def _save_unlocked(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps({_DELIVERED_KEY: sorted(self._delivered), _OWED_KEY: sorted(self._owed)}), encoding="utf-8"
            )
            os.replace(tmp_path, self.path)
        except OSError as e:
            logger.opt(exception=e).warning("Failed to write the auto-open ledger at {}", self.path)

    @property
    def is_history_known(self) -> bool:
        """Whether the delivered set is the whole history of what this workspace has been shown.

        False when there was a file to read and it did not read: a workspace whose chats
        predate this app keeping a ledger at all, or one whose ledger has been lost since.
        """
        return self._is_history_known

    def is_delivered(self, chat_id: ChatId) -> bool:
        with self._lock:
            return chat_id in self._delivered

    def owed_chat_ids(self) -> set[ChatId]:
        with self._lock:
            return set(self._owed)

    def owe(self, chat_id: ChatId) -> bool:
        """Record that the chat is owed its open; False when it already had it or is owed it already."""
        with self._lock:
            if chat_id in self._delivered or chat_id in self._owed:
                return False
            self._owed.add(chat_id)
            self._save_unlocked()
            return True

    def mark_delivered(self, chat_id: ChatId) -> None:
        with self._lock:
            if chat_id in self._delivered and chat_id not in self._owed:
                return
            self._delivered.add(chat_id)
            self._owed.discard(chat_id)
            self._save_unlocked()

    def adopt_delivered(self, chat_ids: Iterable[ChatId]) -> None:
        """Take chats as already shown without showing them, and leave a ledger behind either way.

        What a first boot with no ledger finds is history this app cannot see: every chat the
        Imbue Studio app ever labeled here, back to the workspace's first day. The file is written
        even when there is nothing to adopt, so that its existence is what tells the next boot
        the set it reads is the real one.
        """
        with self._lock:
            self._delivered.update(chat_ids)
            self._is_history_known = True
            self._save_unlocked()

    def forget(self, chat_id: ChatId) -> None:
        """Drop a chat's entry: a destroyed one's, so only live chats are named, or one owed its window again."""
        with self._lock:
            if chat_id not in self._delivered and chat_id not in self._owed:
                return
            self._delivered.discard(chat_id)
            self._owed.discard(chat_id)
            self._save_unlocked()


class AutoOpenReactor(MutableModel):
    """Delivers each open a chat is owed to the clients connected when it can: one, or one per recurrence.

    ``flush`` is what delivers: it is run from a thread of its own, woken by every chat newly
    owed its open and otherwise every ``FLUSH_INTERVAL_SECONDS`` while anything is owed, so a
    client arriving later is found without the shell having to say so.
    """

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    ledger: AutoOpenLedger = Field(description="Which chats are owed their open and which have had it")
    shell: ShellLayoutInterface = Field(description="The shell's client list and its show op")

    _wake: threading.Event = PrivateAttr(default_factory=threading.Event)
    _stop: threading.Event = PrivateAttr(default_factory=threading.Event)
    _thread: threading.Thread | None = PrivateAttr(default=None)

    def note_appeared(self, chat_id: ChatId, labels: Mapping[str, str]) -> None:
        """A chat whose labeled agent the observe stream just added is owed its open unless it already had it.

        A successor agent of an existing chat never carries the label, so a handoff never re-pops a window.
        """
        if not is_auto_open_labeled(labels):
            return
        self.request_open(chat_id)

    def request_open(self, chat_id: ChatId) -> None:
        """A chat this app opened on its own (a seeded chat) is owed its window like a labeled one.

        Held and retried the same way, so a chat seeded while nobody was connected (a new
        workspace opens its first chat at its first boot, before any window shows the workspace)
        gets its window when the first client connects.
        """
        if self.ledger.owe(chat_id):
            self._wake.set()

    def request_open_again(self, chat_id: ChatId) -> None:
        """A chat already shown is owed its window again: a recurring chat is owed one for each recurrence."""
        self.ledger.forget(chat_id)
        self.request_open(chat_id)

    def seed_at_startup(self, labels_by_chat_id: Mapping[ChatId, Mapping[str, str]]) -> None:
        """Decide what each labeled chat found at startup is owed: its open, or nothing.

        A restart normally restores the saved layout rather than reopening windows, so a chat the
        ledger names as shown stays as the user left it, and one it names as owed is still owed.
        A labeled chat it does not name at all appeared while this app was not watching (created
        while it was down or restarting) and is owed its open for as long as the chat exists.

        Except on a boot with no ledger to read, where a chat the ledger does not name means
        nothing: every labeled chat the workspace has is adopted as shown, since the ledger is
        the only thing that could tell the one chat owed a window from a year of delivered ones.
        """
        if not self.ledger.is_history_known:
            adopted = [chat_id for chat_id, labels in labels_by_chat_id.items() if is_auto_open_labeled(labels)]
            self.ledger.adopt_delivered(adopted)
            logger.info(
                "Adopted {} labeled chat(s) as already shown: this workspace had no auto-open ledger to read",
                len(adopted),
            )
            return
        for chat_id, labels in labels_by_chat_id.items():
            self.note_appeared(chat_id, labels)

    def forget(self, chat_id: ChatId) -> None:
        self.ledger.forget(chat_id)

    def pending_chat_ids(self) -> set[ChatId]:
        return self.ledger.owed_chat_ids()

    def flush(self) -> None:
        """Try every held chat against every connected client; the first client the shell shows it to delivers it."""
        pending = self.pending_chat_ids()
        if not pending:
            return
        try:
            client_ids = [client.id for client in self.shell.connected_clients()]
        except ShellAnswerMalformedError as e:
            logger.warning("The shell's client list is not one, so {} chat(s) stay held: {}", len(pending), e)
            return
        except ShellOpError as e:
            # The shell may be restarting; the next wake asks again.
            logger.debug("Could not list the shell's clients, so {} chat(s) stay held: {}", len(pending), e)
            return
        if not client_ids:
            return
        for chat_id in pending:
            accepted = [client_id for client_id in client_ids if self._is_shown(chat_id, client_id)]
            if accepted:
                logger.info("Opened chat {} in {} client(s): {}", chat_id, len(accepted), ", ".join(accepted))
                self.ledger.mark_delivered(chat_id)

    def start(self) -> None:
        """Start the flush thread. Idempotent."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="auto-open-flush", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            # A chat newly owed its open sets the wake, so with nothing owed there is nothing to wait out.
            self._wake.wait(timeout=FLUSH_INTERVAL_SECONDS if self.pending_chat_ids() else None)
            self._wake.clear()
            if self._stop.is_set():
                return
            if self.pending_chat_ids():
                self._flush_logging_failures()

    def _flush_logging_failures(self) -> None:
        try:
            self.flush()
        except (OSError, ValueError, RuntimeError) as e:
            # The thread has to outlive one bad answer from the shell; the next wake retries.
            logger.opt(exception=e).warning("An auto-open flush failed; retrying on the next wake")

    def _is_shown(self, chat_id: ChatId, client_id: ClientId) -> bool:
        """Ask the shell to show the chat root on the chat to one client; whichever way it shows it counts."""
        request = chat_show_args(chat_root_path(chat_id), showing=(), repoint=(), client_id=client_id)
        try:
            self.shell.show(request)
        except ShellAnswerMalformedError as e:
            logger.warning(
                "The shell answered the show of chat {} to client {} with something else, so it is held: {}",
                chat_id,
                client_id,
                e,
            )
            return False
        except ShellOpError as e:
            logger.info("The shell did not show chat {} to client {}, so it is held: {}", chat_id, client_id, e)
            return False
        return True
