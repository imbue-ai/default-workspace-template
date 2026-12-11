"""Stale system state the Caretaker tidies: tickets no one is working, and built-in reports never sent.

Agents record what they could not finish as regular `tk` tickets, and hold others as leases while they work.
Neither gets read again on its own: a problem filed as a ticket sits open, a lease whose holder went away
stays in progress, and a report an agent wrote up for imbue but could not send sits in a file. The check
lists what has been left alone for a while; the Caretaker decides what each one is.
"""

import re
from collections.abc import Sequence
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field

from app_manifest.hardening import TicketFile
from app_manifest.hardening import read_ticket_file
from caretaker.agents import ListedAgent
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure

TICKETS_DIRECTORY: Final[Path] = Path("data/.tickets")
TASKS_DIRECTORY: Final[Path] = Path("data/.tasks")
# How long a ticket goes unchanged before it counts as left alone.
QUIET_FOR: Final[timedelta] = timedelta(days=1)
_OPEN_STATUSES: Final[frozenset[str]] = frozenset(("open", "in_progress"))
# The editing leases `update-app` takes for one turn at a time (`editing service <name>`, `editing critical
# app <name>`).
_EDITING_LEASE_TITLE: Final[re.Pattern[str]] = re.compile(r"editing (service|critical app) \S+")
# The tickets a harden, update or migration pass holds while its worker runs.
_CRYSTALLIZE_TITLE: Final[re.Pattern[str]] = re.compile(r"crystallize (\S+)")
_WORKER_LINE: Final[re.Pattern[str]] = re.compile(r"^Worker: (\S+)\s*$", re.MULTILINE)
# update-self's and migrate-workspace's tickets carry their worker's name as their title.
_PASS_TITLES_NAMING_THEIR_WORKER: Final[frozenset[str]] = frozenset(("update-self", "migrate-workspace"))
_PASS_TITLES_WITHOUT_A_WORKER_NAME: Final[frozenset[str]] = frozenset(("updating workspace",))
# A report written up for imbue and left in a flow's scratch folder; the harden passes' own reports and the
# background-task logs are not.
_REPORT_FILE_NAME: Final[re.Pattern[str]] = re.compile(r".*report.*\.(md|txt|json)", re.IGNORECASE)
_NOT_REPORT_FOLDERS: Final[frozenset[str]] = frozenset(("harden", "run-in-background", "reports"))


class TicketKind(UpperCaseStrEnum):
    """What a ticket is for, which decides what may be done with it."""

    # Held for one turn while an agent edits a creation; an agent not in a turn never needs it.
    EDITING_LEASE = auto()
    # Held across turns while a pass's worker runs.
    PASS = auto()
    # Anything else: a problem, a note, a piece of work.
    OTHER = auto()


class AgentStanding(UpperCaseStrEnum):
    """Where a ticket's holder or worker stands, as the chat app's agent listing says."""

    # It will resume on its own: a turn is in flight, or it has a pending background task.
    BUSY = auto()
    # Listed, not busy and not archived: waiting on the user, or stopped without being archived (a crash).
    IDLE = auto()
    # Carries an `archived_at` label: a worker stopped on purpose. (A handoff renames the chat agent it retires, so
    # that agent's old name finds the chat's new one.)
    ARCHIVED = auto()
    # Not listed under that name.
    GONE = auto()
    # Neither the chat app nor mngr could list the agents, so nothing is known: treated as busy.
    UNKNOWN = auto()


class StaleTicket(FrozenModel):
    """An open ticket nobody has changed for a while."""

    ticket_id: NonEmptyStr = Field(description="The ticket's id")
    title: str = Field(description="Its title")
    status: NonEmptyStr = Field(description="open or in_progress")
    kind: TicketKind = Field(description="What it is for")
    holder: str = Field(description="The agent working it (its assignee); empty when nobody has started it")
    creator: str = Field(description="The chat or agent that filed it; empty when it does not say")
    worker_name: str | None = Field(
        description="For a pass ticket, the worker its pass runs; None when the ticket does not name one"
    )
    changed_at: datetime = Field(description="When the ticket file last changed")
    holder_standing: AgentStanding | None = Field(
        default=None, description="Where its holder stands; None when nobody has started it"
    )
    worker_standing: AgentStanding | None = Field(
        default=None, description="Where the worker its pass runs stands; None when it names no worker"
    )

    @property
    def seen_key(self) -> str:
        """What a seen record calls it."""
        return f"ticket:{self.ticket_id}"

    @property
    def is_standing_unknown(self) -> bool:
        """Whether its holder or worker could not be looked up, no listing being readable."""
        return AgentStanding.UNKNOWN in (self.holder_standing, self.worker_standing)


class LeftoverReport(FrozenModel):
    """A report file in a flow's scratch folder, which may hold built-in issues never sent to imbue."""

    path: NonEmptyStr = Field(description="The file, relative to the workspace root")
    changed_at: datetime = Field(description="When it last changed")

    @property
    def seen_key(self) -> str:
        """What a seen record calls it."""
        return f"report:{self.path}"


@pure
def classify_ticket(ticket: TicketFile) -> tuple[TicketKind, str | None]:
    """The ticket's kind, and the worker a pass ticket names."""
    if _EDITING_LEASE_TITLE.fullmatch(ticket.title):
        return TicketKind.EDITING_LEASE, None
    crystallize = _CRYSTALLIZE_TITLE.fullmatch(ticket.title)
    if crystallize is not None:
        return TicketKind.PASS, f"crystallize-{crystallize.group(1)}"
    worker = _WORKER_LINE.search(ticket.body)
    if worker is not None:
        return TicketKind.PASS, worker.group(1)
    if ticket.title in _PASS_TITLES_NAMING_THEIR_WORKER:
        return TicketKind.PASS, ticket.title
    if ticket.title in _PASS_TITLES_WITHOUT_A_WORKER_NAME:
        return TicketKind.PASS, None
    return TicketKind.OTHER, None


def _changed_at(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def find_stale_tickets(tickets_directory: Path, now: datetime) -> tuple[StaleTicket, ...]:
    """The open and in-progress tickets unchanged for ``QUIET_FOR``, oldest change first; steps, which belong
    to a chat's turn, are left out."""
    if not tickets_directory.is_dir():
        return ()
    stale: list[StaleTicket] = []
    for path in sorted(tickets_directory.glob("*.md")):
        ticket = read_ticket_file(path)
        if ticket is None:
            continue
        fields = ticket.fields
        ticket_id = fields.get("id") or path.stem
        if fields.get("status") not in _OPEN_STATUSES or fields.get("step") == "true" or "-step-" in ticket_id:
            continue
        try:
            changed_at = _changed_at(path)
        except OSError as e:
            logger.debug("Skipping the ticket {}, which cannot be read: {}", path, e)
            continue
        if now - changed_at < QUIET_FOR:
            continue
        kind, worker_name = classify_ticket(ticket)
        stale.append(
            StaleTicket(
                ticket_id=NonEmptyStr(ticket_id),
                title=ticket.title,
                status=NonEmptyStr(fields["status"]),
                kind=kind,
                holder=fields.get("assignee", ""),
                creator=fields.get("agent", ""),
                worker_name=worker_name,
                changed_at=changed_at,
            )
        )
    return tuple(sorted(stale, key=lambda ticket: ticket.changed_at))


def find_leftover_reports(repo_root: Path) -> tuple[LeftoverReport, ...]:
    """The report files in the flows' scratch folders under ``data/.tasks``, oldest change first."""
    tasks_directory = repo_root / TASKS_DIRECTORY
    if not tasks_directory.is_dir():
        return ()
    found: list[LeftoverReport] = []
    for path in sorted(tasks_directory.rglob("*")):
        relative = path.relative_to(tasks_directory)
        folders = relative.parts[:-1]
        # A folder whose name starts with a dot holds a copy of the repository's own files (a staged skill's
        # `.agents/`), whose documents are not reports.
        if (
            not _REPORT_FILE_NAME.fullmatch(path.name)
            or not _NOT_REPORT_FOLDERS.isdisjoint(folders)
            or any(folder.startswith(".") for folder in folders)
        ):
            continue
        try:
            if not path.is_file():
                continue
            changed_at = _changed_at(path)
        except OSError as e:
            logger.debug("Skipping {}, which cannot be read: {}", path, e)
            continue
        found.append(LeftoverReport(path=NonEmptyStr(path.relative_to(repo_root).as_posix()), changed_at=changed_at))
    return tuple(sorted(found, key=lambda report: report.changed_at))


class StaleState(FrozenModel):
    """What the check found left alone."""

    tickets: tuple[StaleTicket, ...] = Field(default=(), description="The tickets unchanged for a while")
    reports: tuple[LeftoverReport, ...] = Field(default=(), description="The report files in flows' scratch folders")

    @property
    def keyed(self) -> tuple[tuple[str, datetime], ...]:
        """Each item's key, as a seen record names it, with when it last changed."""
        return tuple((item.seen_key, item.changed_at) for item in (*self.tickets, *self.reports))


@pure
def standing_of(name: str, agents: Sequence[ListedAgent] | None) -> AgentStanding:
    """Where the agent called ``name`` stands among ``agents``, or UNKNOWN when they could not be listed."""
    if agents is None:
        return AgentStanding.UNKNOWN
    named = [agent for agent in agents if agent.name == name]
    if not named:
        return AgentStanding.GONE
    if any(agent.is_busy for agent in named):
        return AgentStanding.BUSY
    if all(agent.is_archived for agent in named):
        return AgentStanding.ARCHIVED
    return AgentStanding.IDLE


@pure
def with_standings(tickets: Sequence[StaleTicket], agents: Sequence[ListedAgent] | None) -> tuple[StaleTicket, ...]:
    """The tickets with where each one's holder and worker stand."""
    return tuple(
        ticket.model_copy_update(
            to_update(
                ticket.field_ref().holder_standing, standing_of(ticket.holder, agents) if ticket.holder else None
            ),
            to_update(
                ticket.field_ref().worker_standing,
                None if ticket.worker_name is None else standing_of(ticket.worker_name, agents),
            ),
        )
        for ticket in tickets
    )


@pure
def leave_out_own_passes(tickets: Sequence[StaleTicket], own_workers: Sequence[str]) -> tuple[StaleTicket, ...]:
    """The tickets without the ones of the Caretaker's own passes, which its state already follows."""
    return tuple(ticket for ticket in tickets if ticket.worker_name is None or ticket.worker_name not in own_workers)
