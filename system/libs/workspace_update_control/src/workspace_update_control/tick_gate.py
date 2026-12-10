"""Whether this minute of the update dispatcher has anything to do, decided without starting the dispatcher.

Cron runs this ahead of the tick every minute, from the workspace root, with the system ``python3``. The tick's
imports alone cost a few hundred milliseconds of CPU under gVisor, and in a workspace with no update running,
none armed and none to arm it does nothing. Each tick that finishes writes ``TICK_GATE_STAMP_PATH``
(``tick.main``): when it began, the earliest time its next minute could act on the workspace's files as they
then stood, and how the directories it reads stood when it began. This exits ``NOTHING_TO_DO_EXIT_CODE`` only
when that time is past the coming minute and those directories stand exactly as they did; any other exit, a
crash included, runs the tick.

The tick's own writes change the directories too, so a tick that wrote anything is followed by one more.
"""

import os
import time
from typing import Final, NamedTuple

from workspace_update_control.protocol import (
    AGENT_PIDS_DIR,
    TICK_GATE_STAMP_PATH,
    UPDATE_STATE_DIR,
)

NOTHING_TO_DO_EXIT_CODE: Final[int] = 3
# Every file the tick reads in a minute it has nothing to do in: the update state (the run, the schedule, the
# settings, the channel's version, the dispatcher's log, ...) and the agent-pid registry.
WATCHED_DIRS: Final[tuple[str, ...]] = (UPDATE_STATE_DIR, AGENT_PIDS_DIR)
# Cron starts a minute's tick on the minute, and the tick reads the clock a little later: a due time inside the
# coming minute may already have passed when the tick reads it.
_CRON_PERIOD_SECONDS: Final[float] = 60.0
# File times come from a coarser clock than ``time.time()`` (they trail it by milliseconds here), and some
# filesystems keep whole seconds: a write this close to the snapshot may leave every time it shows unchanged.
_SETTLED_AFTER_SECONDS: Final[float] = 2.0


class WatchedEntry(NamedTuple):
    """One watched directory or entry as it stood. ctime moves on every write, rename and copy, and no copy can
    set it back the way one can set back an mtime."""

    path: str
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int


def _entry(path: str, status: os.stat_result) -> WatchedEntry:
    return WatchedEntry(
        path=path,
        inode=status.st_ino,
        size=status.st_size,
        mtime_ns=status.st_mtime_ns,
        ctime_ns=status.st_ctime_ns,
    )


def snapshot_watched() -> list[WatchedEntry]:
    """Each watched directory and every entry in it, sorted; a directory that does not exist contributes
    nothing, and neither does an entry removed while it is read, whose directory then reads as changed."""
    snapshot: list[WatchedEntry] = []
    for directory in WATCHED_DIRS:
        try:
            directory_status = os.stat(directory)
            entries = list(os.scandir(directory))
        except FileNotFoundError:
            continue
        snapshot.append(_entry(directory, directory_status))
        for entry in entries:
            try:
                snapshot.append(_entry(entry.path, entry.stat(follow_symlinks=False)))
            except FileNotFoundError:
                continue
    return sorted(snapshot)


def is_settled(snapshot: list[WatchedEntry], now: float) -> bool:
    """Whether nothing in ``snapshot`` changed so close to ``now`` that a later change could leave it reading
    the same."""
    settled_before_ns = (now - _SETTLED_AFTER_SECONDS) * 1e9
    return all(entry.ctime_ns < settled_before_ns for entry in snapshot)


def _render_snapshot(snapshot: list[WatchedEntry]) -> str:
    """One line per watched entry, each ending in a newline."""
    return "".join(
        "\t".join(str(field) for field in entry) + "\n" for entry in snapshot
    )


def render_stamp(ticked_at: float, due_at: float, snapshot: list[WatchedEntry]) -> str:
    """The stamp's text: ``<ticked_at> <due_at>``, then one line per watched entry."""
    return "%r %r\n%s" % (ticked_at, due_at, _render_snapshot(snapshot))


class TickGateStamp(NamedTuple):
    """What a stamp says: when its tick began, when its next minute is due, and the snapshot's lines."""

    ticked_at: float
    due_at: float
    snapshot_lines: str


def parse_stamp(text: str) -> TickGateStamp | None:
    """The stamp a stamp's text holds; None for text that is not a stamp."""
    head, _, snapshot_lines = text.partition("\n")
    times = head.split(" ")
    if len(times) != 2:
        return None
    try:
        return TickGateStamp(
            ticked_at=float(times[0]),
            due_at=float(times[1]),
            snapshot_lines=snapshot_lines,
        )
    except ValueError:
        return None


def is_tick_needed(now: float) -> bool:
    """True unless the last tick's stamp puts its next due time past the coming minute and the directories it
    reads stand as they did when that tick began."""
    try:
        with open(TICK_GATE_STAMP_PATH, encoding="utf-8") as handle:
            stamp = parse_stamp(handle.read())
    except FileNotFoundError:
        return True
    if stamp is None:
        return True
    # A clock that went back puts the stamp's own minute in the future, and the tick reads the files again.
    if not stamp.ticked_at <= now < stamp.due_at - _CRON_PERIOD_SECONDS:
        return True
    return stamp.snapshot_lines != _render_snapshot(snapshot_watched())


def main() -> int:
    # A stamp or a directory the check cannot read raises, and Python exits 1, which runs the tick.
    return 0 if is_tick_needed(time.time()) else NOTHING_TO_DO_EXIT_CODE
