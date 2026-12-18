import threading
from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set
from contextlib import ExitStack
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import assert_never

from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from notification_outbox.errors import InvalidOutboxRequestError
from notification_outbox.errors import OutboxStoreError
from notification_outbox.inbox_client import INBOX_APP_NAME
from notification_outbox.inbox_client import InboxAnswer
from notification_outbox.inbox_client import InboxClientInterface
from notification_outbox.inbox_client import InboxOperation
from notification_outbox.inbox_client import InboxReply
from notification_outbox.outbox_requests import drop_box_chat_read_entry_id
from notification_outbox.outbox_requests import inbox_operation_for
from notification_outbox.outbox_requests import new_chat_read_entry_id
from notification_outbox.outbox_requests import parse_request
from notification_outbox.store import EntryKind
from notification_outbox.store import IncomingRequest
from notification_outbox.store import OutboxStore
from notification_outbox.store import PendingEntry
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OutboxRoute

# The waits after an entry's first, second, ... failure; the last repeats.
_RETRY_DELAYS: Final[tuple[timedelta, ...]] = (
    timedelta(seconds=15),
    timedelta(seconds=30),
    timedelta(minutes=1),
    timedelta(minutes=2),
    timedelta(minutes=5),
    timedelta(minutes=15),
)
# A 429 is the workspace's daily cap, not the entry's, so it holds every add this long.
_CAP_HOLD: Final[timedelta] = timedelta(minutes=15)
# An entry is given up this long after its sender made it.
GIVE_UP_AFTER: Final[timedelta] = timedelta(hours=72)
# The inbox app takes 500 new entries a day, so 72 hours is at most 1500: a larger backlog cannot all be delivered.
MAX_PENDING_ENTRIES: Final[int] = 2000
# The library waits 8 seconds for the service's answer, so an ingest's attempt ends this long after the request
# arrived, which leaves the rest for the outbox's write and the answer. Finding the app can take 5 of them.
INGEST_DEADLINE_SECONDS: Final[float] = 6.0
# A drain's attempt: the shell's 5 seconds to find the app, then the post's own 5.
DRAIN_DEADLINE_SECONDS: Final[float] = 10.0


class _RetryState(FrozenModel):
    """How often an entry has failed in a row, and when it may be tried again."""

    failure_count: int = Field(description="Failures in a row")
    next_attempt_at: datetime = Field(description="When it is due again")


class _SendGroup(FrozenModel):
    """Entries one request delivers: an add alone, or every chat read of one chat, sent as its latest."""

    entries: tuple[PendingEntry, ...] = Field(description="What a 200 delivers")
    operation: InboxOperation = Field(description="The inbox app's route")
    body: dict[str, object] = Field(description="What is posted")


class _Admission(FrozenModel):
    """A new entry, and what the outbox already holds for it, if anything."""

    entry: PendingEntry = Field(description="The entry the request made")
    held_outcome: InboxOutcome | None = Field(
        description="What became of it when the outbox already held it or it is too old; None when it is to be tried"
    )
    is_persisted: bool = Field(description="Whether the outbox holds it, so a failed attempt leaves it queued")


@pure
def _retry_after_failure(previous: _RetryState | None, now: datetime) -> _RetryState:
    failure_count = 1 if previous is None else previous.failure_count + 1
    delay = _RETRY_DELAYS[min(failure_count, len(_RETRY_DELAYS)) - 1]
    return _RetryState(failure_count=failure_count, next_attempt_at=now + delay)


@pure
def _group_for(entry: PendingEntry, pending: Sequence[PendingEntry]) -> _SendGroup:
    """What one request for ``entry`` delivers: a chat read takes every other chat read of its chat in ``pending``
    with it, and carries the latest look, which views everything the earlier ones would."""
    if entry.kind is not EntryKind.CHAT_READ:
        return _SendGroup(entries=(entry,), operation=inbox_operation_for(entry), body=entry.body)
    chat_id = entry.body.get("chat_id")
    same_chat = {
        other.entry_id: other
        for other in (*pending, entry)
        if other.kind is EntryKind.CHAT_READ and other.body.get("chat_id") == chat_id
    }
    entries = tuple(sorted(same_chat.values(), key=lambda other: (other.created_at, other.entry_id)))
    return _SendGroup(entries=entries, operation=inbox_operation_for(entry), body=entries[-1].body)


@pure
def _narrowed_to(group: _SendGroup, reserved_entry_ids: Set[str]) -> _SendGroup:
    """The part of ``group`` its sender reserved: a request carries only entries no other request is sending."""
    reserved = [entry for entry in group.entries if entry.entry_id in reserved_entry_ids]
    if not reserved:
        return group.model_copy_update(to_update(group.field_ref().entries, ()))
    return _group_for(reserved[-1], reserved)


@pure
def _queued_unless_reserved(admission: _Admission, reserved_entry_ids: Set[str]) -> _Admission:
    """The admission, queued instead when it is to be tried but the request did not reserve its entry, since another
    request carries it."""
    if admission.held_outcome is not None or admission.entry.entry_id in reserved_entry_ids:
        return admission
    return admission.model_copy_update(to_update(admission.field_ref().held_outcome, InboxOutcome.QUEUED))


@pure
def _no_inbox_reason(status: int | None) -> str:
    """Why an answer meant the workspace has no inbox: the app's 404 or 403, or no answer, when no app is
    registered."""
    if status is None:
        return f"no app named {INBOX_APP_NAME} is registered"
    return f"the inbox app answered {status}"


@pure
def _is_too_old_to_send(entry: PendingEntry, now: datetime) -> bool:
    return now - entry.created_at >= GIVE_UP_AFTER


@pure
def _outcome_of_attempt(answer: InboxAnswer | None, is_persisted: bool) -> InboxOutcome:
    """What an ingest's attempt (None: none was made) means to its sender: an entry the inbox app did not take is
    queued when the outbox holds it, and not sent when nothing does."""
    outcome_unless_taken = InboxOutcome.QUEUED if is_persisted else InboxOutcome.NOT_SENT
    match answer:
        case InboxAnswer.ACCEPTED:
            return InboxOutcome.ACCEPTED
        # Refused for good, or a workspace with no inbox, which keeps desktop-only delivery: nothing holds the entry.
        case InboxAnswer.REFUSED | InboxAnswer.NO_INBOX:
            return InboxOutcome.NOT_SENT
        case InboxAnswer.RETRY | InboxAnswer.CAP_REACHED | InboxAnswer.UNREACHABLE | None:
            return outcome_unless_taken
        case _ as unreachable:
            assert_never(unreachable)


class OutboxDrainer(MutableModel):
    """The outbox service's rules: what it queues, when it sends each entry, and what it gives up.

    One lock guards the store and the retry state, and is never held across a request to the inbox app; an entry
    being sent is marked in flight under it, by ``_reserving`` alone."""

    store: OutboxStore = Field(frozen=True, description="The outbox on disk")
    inbox: InboxClientInterface = Field(frozen=True, description="Where entries are sent")
    clock: Callable[[], datetime] = Field(frozen=True, description="The time now, in UTC")

    # Reentrant, so a reservation can be taken in the same critical section as the admission or listing it follows.
    _lock: threading.RLock = PrivateAttr(default_factory=threading.RLock)
    _in_flight_entry_ids: set[str] = PrivateAttr(default_factory=set)
    _retry_by_entry_id: dict[str, _RetryState] = PrivateAttr(default_factory=dict)
    _adds_held_until: datetime | None = PrivateAttr(default=None)
    # An unreachable inbox app holds the whole outbox, on the same schedule an entry is held on.
    _unreachable_retry: _RetryState | None = PrivateAttr(default=None)

    def ingest(self, route: OutboxRoute, body: Mapping[str, object]) -> InboxOutcome:
        """Queue a request a sender handed over and make one attempt to send it, answering what became of it. The
        drop box is admitted first, so a request is never judged before one written there earlier; a drop box
        request that could not be written is left for the drain pass to attempt, so this ingest's attempt alone
        spends its deadline."""
        arrived_at = self.clock()
        entry = parse_request(route, body, chat_read_entry_id=new_chat_read_entry_id())
        with self._lock:
            self._admit_drop_box(self.clock())
        now = self.clock()
        # The new entry is reserved as it is admitted, so no drain pass sends what this ingest will try.
        with ExitStack() as reservations:
            with self._lock:
                admission = self._admit(entry, now, is_from_drop_box=False)
                reserved_entry_ids = reservations.enter_context(
                    self._reserving([entry.entry_id] if admission.held_outcome is None else [])
                )
            admission = _queued_unless_reserved(admission, reserved_entry_ids)
            if admission.held_outcome is not None:
                return admission.held_outcome
            seconds_since_arrival = (self.clock() - arrived_at).total_seconds()
            answer = self._attempt(
                admission, now, INGEST_DEADLINE_SECONDS - seconds_since_arrival, is_from_an_ingest=True
            )
            if not admission.is_persisted:
                # Nothing holds it, so it gets no retry.
                with self._lock:
                    self._retry_by_entry_id.pop(entry.entry_id, None)
            return _outcome_of_attempt(answer, admission.is_persisted)

    @contextmanager
    def _reserving(self, entry_ids: Iterable[str]) -> Generator[frozenset[str], None, None]:
        """Mark in flight, for the block, each of ``entry_ids`` that no other request has in flight, answering those
        it marked; they are released when the block ends, whatever happens in it. Nothing else marks or releases an
        entry."""
        with self._lock:
            reserved_entry_ids = frozenset(
                entry_id for entry_id in entry_ids if entry_id not in self._in_flight_entry_ids
            )
            self._in_flight_entry_ids.update(reserved_entry_ids)
        try:
            yield reserved_entry_ids
        finally:
            with self._lock:
                self._in_flight_entry_ids.difference_update(reserved_entry_ids)

    def ingest_drop_box(self) -> None:
        """Queue every request in the drop box, in the order it was written, without sending any, deleting each file
        once the outbox holds its request or drops it; a request the service would refuse is dropped with a warning.
        One whose write fails keeps its file and, when due, gets an attempt; the file goes once the inbox app takes
        or refuses the request, or the workspace has no inbox."""
        now = self.clock()
        due_by_file_name: dict[str, _Admission] = {}
        with ExitStack() as reservations:
            with self._lock:
                for file_name, unwritten in self._admit_drop_box(now).items():
                    # A request nothing but its file holds waits for its turn.
                    if self._is_inbox_held(now) or not self._is_due(unwritten.entry, now):
                        continue
                    # Its entry is due, so no other request has it in flight.
                    if reservations.enter_context(self._reserving([unwritten.entry.entry_id])):
                        due_by_file_name[file_name] = unwritten
            for file_name, admission in due_by_file_name.items():
                self._attempt_unwritten_drop_box_request(file_name, admission, now)

    def _admit_drop_box(self, now: datetime) -> dict[str, _Admission]:
        """Admit every request in the drop box, in the order it was written, deleting each file once the outbox holds
        its request or drops it, answering the admission of each that could not be written by its file's name. Under
        the lock."""
        unwritten_by_file_name: dict[str, _Admission] = {}
        for request in self.store.list_incoming():
            unwritten = self._admit_drop_box_request(request, now)
            if unwritten is None:
                self.store.discard_incoming(request.file_name)
            else:
                unwritten_by_file_name[request.file_name] = unwritten
        return unwritten_by_file_name

    def _admit_drop_box_request(self, request: IncomingRequest, now: datetime) -> _Admission | None:
        """Admit a drop box request, answering its admission when it could not be written and still needs an
        attempt; None when the outbox now holds the request or dropped it. Under the lock."""
        try:
            entry = parse_request(
                request.route, request.body, chat_read_entry_id=drop_box_chat_read_entry_id(request.file_name)
            )
        except InvalidOutboxRequestError as e:
            logger.warning("Dropped a drop box request to {}: {}", request.route.value, e)
            return None
        admission = self._admit(entry, now, is_from_drop_box=True)
        return admission if admission.held_outcome is None and not admission.is_persisted else None

    def _attempt_unwritten_drop_box_request(self, file_name: str, admission: _Admission, now: datetime) -> None:
        """Try the entry of a drop box request that could not be written, reserved, deleting its file once the inbox
        app took or refused it or the workspace has no inbox; otherwise the file waits for the next scan, on the
        entry's schedule."""
        answer = self._attempt(admission, now, DRAIN_DEADLINE_SECONDS, is_from_an_ingest=False)
        if answer in (InboxAnswer.ACCEPTED, InboxAnswer.REFUSED, InboxAnswer.NO_INBOX):
            with self._lock:
                self.store.discard_incoming(file_name)

    def _admit(self, entry: PendingEntry, now: datetime, is_from_drop_box: bool) -> _Admission:
        """Persist a new entry, unless the outbox already holds it (it is queued) or it is too old to send. An entry
        that cannot be written, as on a full disk, is still to be tried, with the failure logged. Under the lock."""
        if _is_too_old_to_send(entry, now):
            logger.debug("Dropped the {} entry {} unsent, made 72 hours ago", entry.kind, entry.entry_id)
            return _Admission(entry=entry, held_outcome=InboxOutcome.NOT_SENT, is_persisted=False)
        if self.store.has_pending(entry.entry_id):
            return _Admission(entry=entry, held_outcome=InboxOutcome.QUEUED, is_persisted=True)
        try:
            self.store.put(entry)
        except OutboxStoreError as e:
            consequence = (
                "so its drop box file is kept until the inbox app takes or refuses it"
                if is_from_drop_box
                else "so it is tried once and not kept"
            )
            logger.warning("Failed to write the outbox entry {}, {}: {}", entry.entry_id, consequence, e)
            return _Admission(entry=entry, held_outcome=None, is_persisted=False)
        return _Admission(entry=entry, held_outcome=None, is_persisted=True)

    def _attempt(
        self, admission: _Admission, now: datetime, deadline_seconds: float, is_from_an_ingest: bool
    ) -> InboxAnswer | None:
        """Make one attempt to send a new entry the caller reserved, answering the inbox app's answer, or None when
        the app or adds are being held and nothing was sent; ``is_from_an_ingest`` when the entry is the one a socket
        request is answered for. A chat read carries with it each other read of its chat that no other request has in
        flight."""
        entry = admission.entry
        with ExitStack() as reservations:
            with self._lock:
                if self._is_inbox_held(now) or (entry.kind is EntryKind.ADD and self._is_holding_adds(now)):
                    return None
                pending = self.store.list_pending() if entry.kind is EntryKind.CHAT_READ else []
                listed_group = _group_for(entry, pending)
                carried_entry_ids = reservations.enter_context(
                    self._reserving(
                        member.entry_id for member in listed_group.entries if member.entry_id != entry.entry_id
                    )
                )
                group = _narrowed_to(listed_group, carried_entry_ids | {entry.entry_id})
            return self._send(group, deadline_seconds, entry.entry_id if is_from_an_ingest else None)

    def drain_due(self) -> None:
        """Ingest the drop box, give up what is too old or beyond the cap, then send every entry that is due, oldest
        first, until the inbox app cannot be reached."""
        self.ingest_drop_box()
        now = self.clock()
        with self._lock:
            pending = self._give_up_old_entries_beyond_the_cap(self.store.list_pending(), now)
            if self._is_inbox_held(now):
                return
        claimed_entry_ids: set[str] = set()
        for entry in pending:
            if entry.entry_id in claimed_entry_ids:
                continue
            with ExitStack() as reservations:
                with self._lock:
                    # Another request may have delivered part of what the pass listed since it listed it.
                    if not self._is_due(entry, now) or not self.store.has_pending(entry.entry_id):
                        continue
                    listed_group = _group_for(entry, pending)
                    reserved_entry_ids = reservations.enter_context(
                        self._reserving(
                            member.entry_id
                            for member in listed_group.entries
                            if self.store.has_pending(member.entry_id)
                        )
                    )
                    group = _narrowed_to(listed_group, reserved_entry_ids)
                if not group.entries:
                    continue
                claimed_entry_ids.update(member.entry_id for member in group.entries)
                if self._send(group, DRAIN_DEADLINE_SECONDS, None) is InboxAnswer.UNREACHABLE:
                    return

    def _give_up_old_entries_beyond_the_cap(
        self, pending: Sequence[PendingEntry], now: datetime
    ) -> list[PendingEntry]:
        """Delete, unsent, every entry 72 hours old and then the oldest beyond the cap, answering the rest, oldest
        first; under the lock."""
        given_up = [entry for entry in pending if _is_too_old_to_send(entry, now)]
        young = [entry for entry in pending if not _is_too_old_to_send(entry, now)]
        over_the_cap = young[: max(0, len(young) - MAX_PENDING_ENTRIES)]
        kept = young[len(over_the_cap) :]
        for entries, reason in ((given_up, "72 hours old"), (over_the_cap, "beyond the outbox's cap")):
            deleted_entry_ids = [
                entry.entry_id for entry in entries if entry.entry_id not in self._in_flight_entry_ids
            ]
            for entry_id in deleted_entry_ids:
                self._forget_entry(entry_id)
            if deleted_entry_ids:
                logger.warning("Deleted outbox entries {} unsent, {}", ", ".join(deleted_entry_ids), reason)
        return kept

    def _is_due(self, entry: PendingEntry, now: datetime) -> bool:
        if entry.entry_id in self._in_flight_entry_ids:
            return False
        if entry.kind is EntryKind.ADD and self._is_holding_adds(now):
            return False
        retry = self._retry_by_entry_id.get(entry.entry_id)
        return retry is None or retry.next_attempt_at <= now

    def _send(self, group: _SendGroup, deadline_seconds: float, ingested_entry_id: str | None) -> InboxAnswer:
        """Post a group the caller reserved, outside the lock, and settle its entries by the answer;
        ``ingested_entry_id`` names the group's entry a socket request is answered for, if any."""
        reply = self.inbox.post(group.operation, group.body, deadline_seconds)
        with self._lock:
            self._settle(group, reply, ingested_entry_id)
        return reply.answer

    def _settle(self, group: _SendGroup, reply: InboxReply, ingested_entry_id: str | None) -> None:
        """Act on the inbox app's answer to a group; under the lock."""
        now = self.clock()
        entry_ids = ", ".join(entry.entry_id for entry in group.entries)
        match reply.answer:
            case InboxAnswer.ACCEPTED:
                self._unreachable_retry = None
                for entry in group.entries:
                    self._forget_entry(entry.entry_id)
                logger.debug("Delivered outbox entries {} to {}", entry_ids, group.operation.value)
            case InboxAnswer.REFUSED:
                self._unreachable_retry = None
                for entry in group.entries:
                    self._forget_entry(entry.entry_id)
                if reply.status is None:
                    logger.warning("Deleted outbox entries {}, whose body cannot be posted", entry_ids)
                else:
                    logger.warning(
                        "Deleted outbox entries {}, which the inbox app refused with {}", entry_ids, reply.status
                    )
            case InboxAnswer.NO_INBOX:
                self._unreachable_retry = None
                for entry in group.entries:
                    self._forget_entry(entry.entry_id)
                reason = _no_inbox_reason(reply.status)
                # A request answered not_sent says so to its sender, so only what was waiting is worth an info line.
                waiting_entry_ids = [entry.entry_id for entry in group.entries if entry.entry_id != ingested_entry_id]
                if waiting_entry_ids:
                    logger.info(
                        "Deleted outbox entries {} unsent, since the workspace has no inbox: {}",
                        ", ".join(waiting_entry_ids),
                        reason,
                    )
                if ingested_entry_id is not None:
                    logger.debug(
                        "Sent nothing of the new outbox entry {}, since the workspace has no inbox: {}",
                        ingested_entry_id,
                        reason,
                    )
            case InboxAnswer.RETRY | InboxAnswer.CAP_REACHED:
                self._unreachable_retry = None
                if reply.answer is InboxAnswer.CAP_REACHED:
                    self._adds_held_until = now + _CAP_HOLD
                for entry in group.entries:
                    self._retry_by_entry_id[entry.entry_id] = _retry_after_failure(
                        self._retry_by_entry_id.get(entry.entry_id), now
                    )
                logger.debug("Kept outbox entries {}, which the inbox app answered with {}", entry_ids, reply.status)
            case InboxAnswer.UNREACHABLE:
                self._unreachable_retry = _retry_after_failure(self._unreachable_retry, now)
                if reply.status is None:
                    logger.debug(
                        "Failed to reach the inbox app for outbox entries {}, so the outbox waits until {}",
                        entry_ids,
                        self._unreachable_retry.next_attempt_at,
                    )
                else:
                    # An app that answers may be failing on these entries alone: each also waits its own backoff,
                    # counted from the end of the hold, so the next pass sends what is behind it first.
                    for entry in group.entries:
                        self._retry_by_entry_id[entry.entry_id] = _retry_after_failure(
                            self._retry_by_entry_id.get(entry.entry_id), self._unreachable_retry.next_attempt_at
                        )
                    logger.debug(
                        "The inbox app answered outbox entries {} with {}, so the outbox waits until {}",
                        entry_ids,
                        reply.status,
                        self._unreachable_retry.next_attempt_at,
                    )
            case _ as unreachable:
                assert_never(unreachable)

    def _forget_entry(self, entry_id: str) -> None:
        """Delete an entry and its retry state; under the lock."""
        self._retry_by_entry_id.pop(entry_id, None)
        try:
            self.store.remove(entry_id)
        except OutboxStoreError as e:
            logger.warning("Failed to delete the outbox entry {}: {}", entry_id, e)

    def _is_inbox_held(self, now: datetime) -> bool:
        return self._unreachable_retry is not None and now < self._unreachable_retry.next_attempt_at

    def _is_holding_adds(self, now: datetime) -> bool:
        return self._adds_held_until is not None and now < self._adds_held_until
