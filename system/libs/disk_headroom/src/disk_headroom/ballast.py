"""``disk-ballast``: a file of reserved space, given back the moment the disk fills.

The ballast is one file on the workspace's data disk holding :data:`BALLAST_BYTES` of random bytes
(so a compressing filesystem such as btrfs cannot shrink it). When what can still be written drops
below :data:`RELEASE_BELOW_BYTES` the watcher deletes it at once, which hands that room straight
back to the chats and apps while the user frees space.

Writing it back is deliberately slow to happen, so a misread of free space can never make the
ballast fill and give back the disk's last bytes over and over. It is written back only when all of
these hold:

- at least :data:`RESTORE_COOLDOWN_SECONDS` have passed since it was released (and, after a failed
  write, a wait that doubles from that up to :data:`MAX_RESTORE_COOLDOWN_SECONDS`);
- free space has stayed above :data:`RESTORE_ABOVE_BYTES` on every check for
  :data:`RESTORE_SUSTAINED_SECONDS`;
- the free-space reading is trusted: never while a cloud machine's quota file has gone stale.
"""

import os
import threading
import time
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Final, NamedTuple

import click

from disk_headroom.space import HOST_DISKINFO_PATH, is_host_quota_stale, read_disk_space

BALLAST_BYTES: Final[int] = 256 * 1024**2
RELEASE_BELOW_BYTES: Final[int] = 64 * 1024**2
RESTORE_ABOVE_BYTES: Final[int] = BALLAST_BYTES + 2 * 1024**3
RESTORE_SUSTAINED_SECONDS: Final[float] = 30 * 60.0
RESTORE_COOLDOWN_SECONDS: Final[float] = 60 * 60.0
MAX_RESTORE_COOLDOWN_SECONDS: Final[float] = 24 * 60 * 60.0
DEFAULT_BALLAST_PATH: Final[Path] = Path("data/.state/disk_ballast/ballast.bin")
_POLL_SECONDS: Final[float] = 10.0
_CHUNK_BYTES: Final[int] = 1024**2


class BallastAction(Enum):
    NONE = "none"
    RELEASED = "released"
    RESTORED = "restored"
    RESTORE_FAILED = "restore_failed"


class BallastState(NamedTuple):
    """What the watcher remembers between checks."""

    # When free space last rose above the restore line and has stayed there since; None otherwise.
    room_since: float | None = None
    # No write-back before this moment.
    not_before: float = 0.0
    # Write-backs that failed in a row, which doubles the wait after each.
    failures: int = 0


class FreeReading(NamedTuple):
    free_bytes: int
    # False when the figure cannot be relied on (a cloud quota file that stopped being rewritten).
    is_trusted: bool


def keep_ballast(
    ballast_path: Path,
    reading: FreeReading,
    now: float,
    state: BallastState,
    ballast_bytes: int = BALLAST_BYTES,
) -> tuple[BallastAction, BallastState]:
    """One check: release the ballast on a nearly full disk at once; write it back only after a long, sure wait."""
    is_present = ballast_path.exists()
    if is_present:
        if reading.free_bytes < RELEASE_BELOW_BYTES:
            ballast_path.unlink(missing_ok=True)
            # btrfs shows the freed room only once its transaction commits, up to 30 s later.
            os.sync()
            return BallastAction.RELEASED, BallastState(
                not_before=now + RESTORE_COOLDOWN_SECONDS
            )
        return BallastAction.NONE, state
    if not reading.is_trusted or reading.free_bytes <= RESTORE_ABOVE_BYTES:
        return BallastAction.NONE, state._replace(room_since=None)
    room_since = state.room_since if state.room_since is not None else now
    if now < state.not_before or now - room_since < RESTORE_SUSTAINED_SECONDS:
        return BallastAction.NONE, state._replace(room_since=room_since)
    try:
        _write_ballast(ballast_path, ballast_bytes)
    except OSError:
        wait = min(
            RESTORE_COOLDOWN_SECONDS * 2**state.failures, MAX_RESTORE_COOLDOWN_SECONDS
        )
        return BallastAction.RESTORE_FAILED, BallastState(
            not_before=now + wait, failures=state.failures + 1
        )
    return BallastAction.RESTORED, BallastState()


def _write_ballast(ballast_path: Path, ballast_bytes: int) -> None:
    """Write the ballast beside its final name and move it into place, so a partial one never counts."""
    ballast_path.parent.mkdir(parents=True, exist_ok=True)
    partial = ballast_path.with_name(ballast_path.name + ".partial")
    chunk = os.urandom(min(_CHUNK_BYTES, ballast_bytes))
    try:
        with partial.open("wb") as out:
            written = 0
            while written < ballast_bytes:
                piece = chunk[: ballast_bytes - written]
                out.write(piece)
                written += len(piece)
            out.flush()
            os.fsync(out.fileno())
        partial.replace(ballast_path)
    except OSError:
        partial.unlink(missing_ok=True)
        raise


@click.command(
    help="Keep a file of reserved disk space, deleted when the disk fills and written back much later."
)
@click.option(
    "--path",
    "ballast_path",
    type=click.Path(path_type=Path),
    default=DEFAULT_BALLAST_PATH,
    show_default=True,
    help="Where the ballast lives (on the disk it protects).",
)
def main(ballast_path: Path) -> None:
    measured = ballast_path.parent if ballast_path.parent.exists() else Path(".")

    def read() -> FreeReading:
        now = time.time()
        return FreeReading(
            free_bytes=read_disk_space(measured).free,
            is_trusted=not is_host_quota_stale(HOST_DISKINFO_PATH, now),
        )

    state = _check_and_report(ballast_path, read, BallastState())
    stop = threading.Event()
    while not stop.wait(_POLL_SECONDS):
        state = _check_and_report(ballast_path, read, state)


def _check_and_report(
    ballast_path: Path, read: Callable[[], FreeReading], state: BallastState
) -> BallastState:
    try:
        action, state = keep_ballast(ballast_path, read(), time.time(), state)
    except OSError as e:
        click.echo(f"disk-ballast: could not check {ballast_path}: {e}", err=True)
        return state
    size = f"{BALLAST_BYTES // 1024**2} MiB"
    if action is BallastAction.RELEASED:
        click.echo(f"disk-ballast: the disk is nearly full; released {size}", err=True)
    elif action is BallastAction.RESTORED:
        click.echo(
            f"disk-ballast: the disk has had room for a while; reserved {size}",
            err=True,
        )
    elif action is BallastAction.RESTORE_FAILED:
        click.echo(
            f"disk-ballast: could not reserve {size}; waiting before trying again",
            err=True,
        )
    return state
