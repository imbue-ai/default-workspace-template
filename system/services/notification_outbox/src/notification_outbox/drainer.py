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
from enum import auto
from pathlib import Path
from typing import Final
from typing import assert_never

from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr

from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from notification_outbox.connector import ConnectorAnswer
from notification_outbox.connector import ConnectorClientInterface
from notification_outbox.connector import ConnectorReply
from notification_outbox.errors import InvalidOutboxRequestError
from notification_outbox.errors import OutboxStoreError
from notification_outbox.outbox_requests import SettledReport
from notification_outbox.outbox_requests import connector_body_for
from notification_outbox.outbox_requests import connector_path_for
from notification_outbox.outbox_requests import drop_box_chat_read_entry_id
from notification_outbox.outbox_requests import is_permission_request
from notification_outbox.outbox_requests import new_chat_read_entry_id
from notification_outbox.outbox_requests import parse_request
from notification_outbox.outbox_requests import view_entry
from notification_outbox.store import EntryKind
from notification_outbox.store import IncomingRequest
from notification_outbox.store import OutboxStore
from notification_outbox.store import PendingEntry
from notification_sender.outbox_client import InboxOutcome
from notification_sender.outbox_client import OutboxRoute
from share_gateway.materials import ShareMaterials
from share_gateway.materials import read_share_materials
from share_gateway.materials import share_materials_digest

# The waits after an entry's first, second, ... failure; the last repeats.
_RETRY_DELAYS: Final[tuple[timedelta, ...]] = (
    timedelta(seconds=15),
    timedelta(seconds=30),
    timedelta(minutes=1),
    timedelta(minutes=2),
    timedelta(minutes=5),
    timedelta(minutes=15),
)
# A 429 is the workspace's limit, not the entry's, so it holds every add this long.
_RATE_LIMIT_HOLD: Final[timedelta] = timedelta(minutes=15)
# An entry is given up this long after its sender made it, well inside the 7 days the connector recognises a replay.
GIVE_UP_AFTER: Final[timedelta] = timedelta(hours=72)
# The connector takes 500 new entries a day, so 72 hours is at most 1500: a larger backlog cannot all be delivered.
MAX_PENDING_ENTRIES: Final[int] = 2000
# A permission request is remembered as long as the inbox keeps an unviewed entry, unless the cap evicts it first.
LEDGER_RETENTION: Final[timedelta] = timedelta(days=30)
MAX_LEDGER_RECORDS: Final[int] = 5000


class _RetryState(FrozenModel):
    """How often an entry has failed in a row, and when it may be tried again."""

    failure_count: int = Field(description="Failures in a row")
    next_attempt_at: datetime = Field(description="When it is due again")


class _SendGroup(FrozenModel):
    """Entries one request delivers: an add or a view alone, or every chat read of one chat, sent as its latest."""

    entries: tuple[PendingEntry, ...] = Field(description="What a 200 delivers")
    path: str = Field(description="The connector route")
    body: dict[str, object] = Field(description="What is posted")


class _Admission(FrozenModel):
    """A new entry, and what the outbox already holds for it, if anything."""

    entry: PendingEntry = Field(description="The entry the request made")
    held_outcome: InboxOutcome | None = Field(
        description="What became of it when the outbox already held what it asks or it is too old; None when it is "
        "to be tried"
    )
    is_persisted: bool = Field(description="Whether the outbox holds it, so a failed attempt leaves it queued")


class _ShareEnvProblem(UpperCaseStrEnum):
    """Why there are no share materials to send with."""

    # share.env is gone: web access is off, so nothing is sent or kept.
    ABSENT = auto()
    # share.env exists but cannot be read or parsed now, which is taken as passing.
    UNUSABLE = auto()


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
        return _SendGroup(entries=(entry,), path=connector_path_for(entry), body=connector_body_for(entry))
    chat_id = entry.body.get("chat_id")
    same_chat = {
        other.entry_id: other
        for other in (*pending, entry)
        if other.kind is EntryKind.CHAT_READ and other.body.get("chat_id") == chat_id
    }
    entries = tuple(sorted(same_chat.values(), key=lambda other: (other.created_at, other.entry_id)))
    return _SendGroup(entries=entries, path=connector_path_for(entry), body=entries[-1].body)


@pure
def _narrowed_to(group: _SendGroup, reserved_entry_ids: Set[str]) -> _SendGroup:
    """The part of ``group`` its sender reserved: a request carries only entries no other request is sending."""
    reserved = [entry for entry in group.entries if entry.entry_id in reserved_entry_ids]
    if not reserved:
        return group.model_copy_update(to_update(group.field_ref().entries, ()))
    return _group_for(reserved[-1], reserved)


@pure
def _queued_unless_reserved(admissions: Sequence[_Admission], reserved_entry_ids: Set[str]) -> list[_Admission]:
    """A request's admissions, with each one to be tried whose entry the request did not reserve queued instead,
    since another request carries it; of two that make the same entry, only the first is tried."""
    unclaimed_entry_ids = set(reserved_entry_ids)
    result: list[_Admission] = []
    for admission in admissions:
        if admission.held_outcome is None:
            if admission.entry.entry_id in unclaimed_entry_ids:
                unclaimed_entry_ids.remove(admission.entry.entry_id)
            else:
                admission = admission.model_copy_update(
                    to_update(admission.field_ref().held_outcome, InboxOutcome.QUEUED)
                )
        result.append(admission)
    return result


@pure
def _is_too_old_to_send(entry: PendingEntry, now: datetime) -> bool:
    return now - entry.created_at >= GIVE_UP_AFTER


@pure
def _outcome_of_attempt(answer: ConnectorAnswer | None, is_persisted: bool) -> InboxOutcome:
    """What an ingest's attempt (None: none was made) means to its sender: an entry the connector did not take is
    queued when the outbox holds it, and not sent when nothing does."""
    outcome_unless_taken = InboxOutcome.QUEUED if is_persisted else InboxOutcome.NOT_SENT
    match answer:
        case ConnectorAnswer.ACCEPTED:
            return InboxOutcome.ACCEPTED
        case ConnectorAnswer.REFUSED:
            return InboxOutcome.NOT_SENT
        case ConnectorAnswer.RETRY | ConnectorAnswer.RATE_LIMITED | ConnectorAnswer.UNREACHABLE | None:
            return outcome_unless_taken
        case _ as unreachable:
            assert_never(unreachable)


@pure
def _combined_outcome(outcomes: Sequence[InboxOutcome]) -> InboxOutcome:
    """A report's outcome from its parts': queued while any part waits, else accepted when the connector took any."""
    if InboxOutcome.QUEUED in outcomes:
        return InboxOutcome.QUEUED
    elif InboxOutcome.ACCEPTED in outcomes:
        return InboxOutcome.ACCEPTED
    else:
        return InboxOutcome.NOT_SENT


class OutboxDrainer(MutableModel):
    """The outbox service's rules: what it queues, when it sends each entry, and what it gives up.

    One lock guards the store, the ledger and the retry state, and is never held across a connector request; an
    entry being sent is marked in flight under it, by ``_reserving`` alone."""

    store: OutboxStore = Field(frozen=True, description="The outbox on disk")
    connector: ConnectorClientInterface = Field(frozen=True, description="Where entries are sent")
    share_env_path: Path = Field(
        frozen=True, description="share.env, the share's materials, which is absent while web access is off"
    )
    clock: Callable[[], datetime] = Field(frozen=True, description="The time now, in UTC")

    # Reentrant, so a reservation can be taken in the same critical section as the admission or listing it follows.
    _lock: threading.RLock = PrivateAttr(default_factory=threading.RLock)
    _in_flight_entry_ids: set[str] = PrivateAttr(default_factory=set)
    _retry_by_entry_id: dict[str, _RetryState] = PrivateAttr(default_factory=dict)
    _adds_held_until: datetime | None = PrivateAttr(default=None)
    # An unreachable connector holds the whole outbox, on the same schedule an entry is held on.
    _unreachable_retry: _RetryState | None = PrivateAttr(default=None)
    # The share materials last seen, by digest: a new share may end whatever the retries were waiting out.
    _materials_digest: str | None = PrivateAttr(default=None)

    def ingest(self, route: OutboxRoute, body: Mapping[str, object]) -> InboxOutcome:
        """Queue a request a sender handed over and make one attempt to send it, answering what became of it. The
        drop box is ingested first, so a report is never judged before a request written there earlier."""
        request = parse_request(route, body, chat_read_entry_id=new_chat_read_entry_id())
        self.ingest_drop_box()
        materials = self._current_materials()
        if materials is _ShareEnvProblem.ABSENT:
            return InboxOutcome.NOT_SENT
        now = self.clock()
        if materials is _ShareEnvProblem.UNUSABLE:
            # Queued for the drain, which retries once share.env can be used again.
            with self._lock:
                admissions = self._admit_request(request, now, is_from_drop_box=False)
            logger.warning("Failed to read share.env, which exists, so the outbox queued a request without sending it")
            return _combined_outcome(
                [
                    admission.held_outcome
                    if admission.held_outcome is not None
                    else (InboxOutcome.QUEUED if admission.is_persisted else InboxOutcome.NOT_SENT)
                    for admission in admissions
                ]
            )
        # Each new entry is reserved as it is admitted, so no drain pass sends what this ingest will try.
        with ExitStack() as reservations:
            with self._lock:
                admissions = self._admit_request(request, now, is_from_drop_box=False)
                reserved_entry_ids = reservations.enter_context(
                    self._reserving(
                        admission.entry.entry_id for admission in admissions if admission.held_outcome is None
                    )
                )
            return self._attempt_admitted(materials, _queued_unless_reserved(admissions, reserved_entry_ids), now)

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

    def _attempt_admitted(
        self, materials: ShareMaterials, admissions: Sequence[_Admission], now: datetime
    ) -> InboxOutcome:
        """Make an ingest's attempts, each of an entry it reserved, and combine their outcomes. A settled report's
        views are tried in turn until one fails, and the rest wait in the outbox for the drain. One nothing holds,
        its write having failed, gets its one attempt whatever came before, and the report is not sent unless every
        such view was taken."""
        outcomes: list[InboxOutcome] = []
        is_failing = False
        is_any_unwritten_view_lost = False
        for admission in admissions:
            if admission.held_outcome is not None:
                outcomes.append(admission.held_outcome)
            elif is_failing and admission.is_persisted:
                outcomes.append(InboxOutcome.QUEUED)
            else:
                outcome = _outcome_of_attempt(self._attempt(materials, admission, now), admission.is_persisted)
                if admission.is_persisted:
                    is_failing = outcome is not InboxOutcome.ACCEPTED
                else:
                    # Nothing holds it, so it gets no retry.
                    with self._lock:
                        self._retry_by_entry_id.pop(admission.entry.entry_id, None)
                    is_any_unwritten_view_lost = is_any_unwritten_view_lost or outcome is not InboxOutcome.ACCEPTED
                outcomes.append(outcome)
        return InboxOutcome.NOT_SENT if is_any_unwritten_view_lost else _combined_outcome(outcomes)

    def ingest_drop_box(self) -> None:
        """Queue every request in the drop box, in the order it was written, without sending any, deleting each file
        once the outbox holds its request or drops it: with web access off every one is dropped, and a request the
        service would refuse is dropped with a warning. One whose write fails keeps its file and, when due, gets an
        attempt; the file goes once the connector takes or refuses the request."""
        materials = self._current_materials()
        now = self.clock()
        unwritten_by_file_name: dict[str, list[_Admission]] = {}
        with ExitStack() as reservations:
            with self._lock:
                incoming = self.store.list_incoming()
                if materials is _ShareEnvProblem.ABSENT:
                    for request in incoming:
                        self.store.discard_incoming(request.file_name)
                    if incoming:
                        logger.debug("Dropped {} drop box requests unsent, since web access is off", len(incoming))
                    return
                for request in incoming:
                    unwritten = self._admit_drop_box_request(request, now)
                    if not unwritten:
                        self.store.discard_incoming(request.file_name)
                        continue
                    # A request nothing but its file holds waits for its turn, and for share.env to be usable.
                    if materials is _ShareEnvProblem.UNUSABLE or self._is_connector_held(now):
                        continue
                    if not all(self._is_due(admission.entry, now) for admission in unwritten):
                        continue
                    entry_ids = [admission.entry.entry_id for admission in unwritten]
                    reserved_entry_ids = reservations.enter_context(self._reserving(entry_ids))
                    # Its entries are due, so no other request has them in flight; a file that makes one entry twice
                    # reserves it once, and waits for the next scan.
                    if len(reserved_entry_ids) == len(entry_ids):
                        unwritten_by_file_name[request.file_name] = unwritten
            if not isinstance(materials, ShareMaterials):
                return
            for file_name, admissions in unwritten_by_file_name.items():
                self._attempt_unwritten_drop_box_request(materials, file_name, admissions, now)

    def _admit_drop_box_request(self, request: IncomingRequest, now: datetime) -> list[_Admission]:
        """Admit a drop box request, answering the admissions that could not be written and still need an attempt;
        none when the outbox now holds the request or dropped it. Under the lock."""
        try:
            parsed = parse_request(
                request.route, request.body, chat_read_entry_id=drop_box_chat_read_entry_id(request.file_name)
            )
        except InvalidOutboxRequestError as e:
            logger.warning("Dropped a drop box request to {}: {}", request.route.value, e)
            return []
        admissions = self._admit_request(parsed, now, is_from_drop_box=True)
        return [admission for admission in admissions if admission.held_outcome is None and not admission.is_persisted]

    def _attempt_unwritten_drop_box_request(
        self, materials: ShareMaterials, file_name: str, admissions: Sequence[_Admission], now: datetime
    ) -> None:
        """Try every entry of a drop box request that could not be written, all reserved, deleting its file once
        the connector took or refused each; otherwise the file waits for the next scan, on the entries' schedule."""
        answers = [self._attempt(materials, admission, now) for admission in admissions]
        if all(answer in (ConnectorAnswer.ACCEPTED, ConnectorAnswer.REFUSED) for answer in answers):
            with self._lock:
                self.store.discard_incoming(file_name)

    def _admit_request(
        self, request: PendingEntry | SettledReport, now: datetime, is_from_drop_box: bool
    ) -> list[_Admission]:
        """The entries a request makes, each persisted unless the outbox already holds what it asks; a settled
        report makes a view only of each request the outbox queued or delivered, since the connector never had the
        others from it. Under the lock."""
        if isinstance(request, PendingEntry):
            entries = [request]
        else:
            ledger = self.store.read_ledger()
            entries = [
                view_entry(notification_id, request.reported_at)
                for notification_id in request.notification_ids
                if notification_id in ledger
            ]
        return [self._admit(entry, now, is_from_drop_box) for entry in entries]

    def _admit(self, entry: PendingEntry, now: datetime, is_from_drop_box: bool) -> _Admission:
        """Persist a new entry, unless the outbox already holds what it asks (an entry already waiting is queued,
        and a permission request in the ledger was accepted) or it is too old to send. An entry that cannot be
        written, as on a full disk, is still to be tried, with the failure logged. Under the lock."""
        if _is_too_old_to_send(entry, now):
            logger.debug("Dropped the {} entry {} unsent, made 72 hours ago", entry.kind, entry.entry_id)
            return _Admission(entry=entry, held_outcome=InboxOutcome.NOT_SENT, is_persisted=False)
        if self.store.has_pending(entry.entry_id):
            return _Admission(entry=entry, held_outcome=InboxOutcome.QUEUED, is_persisted=True)
        if is_permission_request(entry) and entry.entry_id in self.store.read_ledger():
            return _Admission(entry=entry, held_outcome=InboxOutcome.ACCEPTED, is_persisted=False)
        try:
            self.store.put(entry)
        except OutboxStoreError as e:
            consequence = (
                "so its drop box file is kept until the connector takes or refuses it"
                if is_from_drop_box
                else "so it is tried once and not kept"
            )
            logger.warning("Failed to write the outbox entry {}, {}: {}", entry.entry_id, consequence, e)
            return _Admission(entry=entry, held_outcome=None, is_persisted=False)
        if is_permission_request(entry):
            self._record_in_ledger(entry.entry_id, now)
        return _Admission(entry=entry, held_outcome=None, is_persisted=True)

    def _attempt(self, materials: ShareMaterials, admission: _Admission, now: datetime) -> ConnectorAnswer | None:
        """Make one attempt to send a new entry the caller reserved, answering the connector's answer, or None when
        the connector or adds are being held and nothing was sent. A chat read carries with it each other read of
        its chat that no other request has in flight."""
        entry = admission.entry
        with ExitStack() as reservations:
            with self._lock:
                if self._is_connector_held(now) or (entry.kind is EntryKind.ADD and self._is_holding_adds(now)):
                    return None
                pending = self.store.list_pending() if entry.kind is EntryKind.CHAT_READ else []
                listed_group = _group_for(entry, pending)
                carried_entry_ids = reservations.enter_context(
                    self._reserving(
                        member.entry_id for member in listed_group.entries if member.entry_id != entry.entry_id
                    )
                )
                group = _narrowed_to(listed_group, carried_entry_ids | {entry.entry_id})
            return self._send(materials, group)

    def drain_due(self) -> None:
        """Ingest the drop box, give up what is too old or beyond the cap, then send every entry that is due, oldest
        first, until the connector cannot be reached."""
        self.ingest_drop_box()
        materials = self._current_materials()
        if materials is _ShareEnvProblem.ABSENT:
            with self._lock:
                self._forget_every_waiting_entry()
            return
        now = self.clock()
        with self._lock:
            pending = self._give_up_old_entries_beyond_the_cap(self.store.list_pending(), now)
            self._prune_ledger(now)
            if materials is _ShareEnvProblem.UNUSABLE:
                self._hold_due_entries_until_share_env_can_be_used(pending, now)
                return
            if self._is_connector_held(now):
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
                if self._send(materials, group) is ConnectorAnswer.UNREACHABLE:
                    return

    def _current_materials(self) -> ShareMaterials | _ShareEnvProblem:
        """The share's materials now, or why there are none: web access is off only when share.env is absent, and
        one that exists but cannot be read or parsed is taken as passing. A share that changed since the materials
        were last read makes everything due at once."""
        try:
            materials = read_share_materials(self.share_env_path)
        # A file that is not UTF-8 escapes the reader; it is unusable like any other. The error is not logged, since
        # it quotes the file's bytes, the relay token's among them.
        except ValueError:
            return _ShareEnvProblem.UNUSABLE
        if materials is None:
            return _ShareEnvProblem.UNUSABLE if self.share_env_path.exists() else _ShareEnvProblem.ABSENT
        digest = share_materials_digest(materials)
        with self._lock:
            if self._materials_digest is not None and digest != self._materials_digest:
                # The 429 hold stays: the limit is the workspace's, which a new token does not reset.
                logger.debug("Read new share materials, so every outbox entry is due at once")
                self._retry_by_entry_id.clear()
                self._unreachable_retry = None
            self._materials_digest = digest
        return materials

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

    def _prune_ledger(self, now: datetime) -> None:
        """Forget permission requests recorded 30 days ago, and the oldest beyond the ledger's cap; under the lock."""
        ledger = self.store.read_ledger()
        recent = sorted(
            (
                (request_id, recorded_at)
                for request_id, recorded_at in ledger.items()
                if now - recorded_at <= LEDGER_RETENTION
            ),
            key=lambda record: record[1],
        )
        kept = dict(recent[max(0, len(recent) - MAX_LEDGER_RECORDS) :])
        if len(kept) == len(ledger):
            return
        evicted_request_ids = [request_id for request_id, _recorded_at in recent[: len(recent) - len(kept)]]
        if evicted_request_ids:
            logger.warning("Forgot permission requests {}, beyond the ledger's cap", ", ".join(evicted_request_ids))
        self._write_ledger(kept)

    def _hold_due_entries_until_share_env_can_be_used(self, pending: Sequence[PendingEntry], now: datetime) -> None:
        """Count a failed attempt for every due entry, unsent and kept, since share.env cannot be used; under the
        lock."""
        due = [entry for entry in pending if self._is_due(entry, now)]
        for entry in due:
            self._retry_by_entry_id[entry.entry_id] = _retry_after_failure(
                self._retry_by_entry_id.get(entry.entry_id), now
            )
        if due:
            logger.warning(
                "Failed to read share.env, which exists, so the outbox sent none of its {} due entries", len(due)
            )

    def _forget_every_waiting_entry(self) -> None:
        """Delete every entry not being sent, unsent, since web access is off; under the lock."""
        deleted_entry_ids = [
            entry.entry_id for entry in self.store.list_pending() if entry.entry_id not in self._in_flight_entry_ids
        ]
        for entry_id in deleted_entry_ids:
            self._forget_entry(entry_id)
        if deleted_entry_ids:
            logger.debug("Deleted outbox entries {} unsent, since web access is off", ", ".join(deleted_entry_ids))

    def _is_due(self, entry: PendingEntry, now: datetime) -> bool:
        if entry.entry_id in self._in_flight_entry_ids:
            return False
        if entry.kind is EntryKind.ADD and self._is_holding_adds(now):
            return False
        retry = self._retry_by_entry_id.get(entry.entry_id)
        return retry is None or retry.next_attempt_at <= now

    def _send(self, materials: ShareMaterials, group: _SendGroup) -> ConnectorAnswer:
        """Post a group the caller reserved, outside the lock, and settle its entries by the answer."""
        reply = self.connector.post(materials, group.path, group.body)
        with self._lock:
            self._settle(group, reply)
        return reply.answer

    def _settle(self, group: _SendGroup, reply: ConnectorReply) -> None:
        """Act on the connector's answer to a group; under the lock."""
        now = self.clock()
        entry_ids = ", ".join(entry.entry_id for entry in group.entries)
        match reply.answer:
            case ConnectorAnswer.ACCEPTED:
                self._unreachable_retry = None
                for entry in group.entries:
                    self._forget_entry(entry.entry_id)
                    if is_permission_request(entry):
                        self._record_in_ledger(entry.entry_id, now)
                    elif entry.kind is EntryKind.VIEWED:
                        self._forget_in_ledger(str(entry.body["notification_id"]))
                    else:
                        pass
                logger.debug("Delivered outbox entries {} to {}", entry_ids, group.path)
            case ConnectorAnswer.REFUSED:
                self._unreachable_retry = None
                for entry in group.entries:
                    self._forget_entry(entry.entry_id)
                logger.warning(
                    "Deleted outbox entries {}, which the connector refused with {}", entry_ids, reply.status
                )
            case ConnectorAnswer.RETRY | ConnectorAnswer.RATE_LIMITED:
                self._unreachable_retry = None
                if reply.answer is ConnectorAnswer.RATE_LIMITED:
                    self._adds_held_until = now + _RATE_LIMIT_HOLD
                for entry in group.entries:
                    self._retry_by_entry_id[entry.entry_id] = _retry_after_failure(
                        self._retry_by_entry_id.get(entry.entry_id), now
                    )
                logger.debug("Kept outbox entries {}, which the connector answered with {}", entry_ids, reply.status)
            case ConnectorAnswer.UNREACHABLE:
                self._unreachable_retry = _retry_after_failure(self._unreachable_retry, now)
                logger.debug(
                    "Failed to reach the connector, so the outbox waits until {}",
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

    def _record_in_ledger(self, request_id: str, now: datetime) -> None:
        """Remember a permission request the outbox queued or delivered, from when it first did; under the lock."""
        ledger = self.store.read_ledger()
        if request_id in ledger:
            return
        ledger[request_id] = now
        self._write_ledger(ledger)

    def _forget_in_ledger(self, request_id: str) -> None:
        """Forget a permission request whose view the connector took; under the lock."""
        ledger = self.store.read_ledger()
        if ledger.pop(request_id, None) is not None:
            self._write_ledger(ledger)

    def _write_ledger(self, ledger: Mapping[str, datetime]) -> None:
        try:
            self.store.write_ledger(ledger)
        except OutboxStoreError as e:
            logger.warning("Failed to write the outbox's ledger of permission requests: {}", e)

    def _is_connector_held(self, now: datetime) -> bool:
        return self._unreachable_retry is not None and now < self._unreachable_retry.next_attempt_at

    def _is_holding_adds(self, now: datetime) -> bool:
        return self._adds_held_until is not None and now < self._adds_held_until
