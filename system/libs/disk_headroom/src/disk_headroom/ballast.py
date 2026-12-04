"""``disk-ballast``: a file of reserved space, given back the moment the disk fills.

The ballast is one file on the workspace's data disk. While there is plenty of room it exists and
holds :data:`BALLAST_BYTES`; when what can still be written drops below :data:`RELEASE_BELOW_BYTES`
the watcher deletes it, which hands that much room straight back to the chats and apps, so they can
keep writing while the user frees space. Once the disk has room again (more than
:data:`RESTORE_ABOVE_BYTES` free) the ballast is written back, ready for the next time.

Its bytes are random, so a compressing filesystem (btrfs) cannot shrink it to nothing.
"""

import os
import threading
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Final

import click

from disk_headroom.space import read_disk_space

BALLAST_BYTES: Final[int] = 256 * 1024**2
RELEASE_BELOW_BYTES: Final[int] = 64 * 1024**2
RESTORE_ABOVE_BYTES: Final[int] = BALLAST_BYTES + 1024**3
DEFAULT_BALLAST_PATH: Final[Path] = Path("data/.state/disk_ballast/ballast.bin")
_POLL_SECONDS: Final[float] = 10.0
_CHUNK_BYTES: Final[int] = 1024**2


class BallastAction(Enum):
    NONE = "none"
    RELEASED = "released"
    RESTORED = "restored"


def keep_ballast(
    ballast_path: Path,
    read_free_bytes: Callable[[], int],
    ballast_bytes: int = BALLAST_BYTES,
    release_below_bytes: int = RELEASE_BELOW_BYTES,
    restore_above_bytes: int = RESTORE_ABOVE_BYTES,
) -> BallastAction:
    """One check: delete the ballast on a nearly full disk, write it back once there is room again."""
    free_bytes = read_free_bytes()
    is_present = ballast_path.exists()
    if is_present and free_bytes < release_below_bytes:
        ballast_path.unlink(missing_ok=True)
        # btrfs shows the freed room only once its transaction commits, up to 30 s later.
        os.sync()
        return BallastAction.RELEASED
    if not is_present and free_bytes > restore_above_bytes:
        _write_ballast(ballast_path, ballast_bytes)
        return BallastAction.RESTORED
    return BallastAction.NONE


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
    help="Keep a file of reserved disk space, deleted when the disk fills and written back later."
)
@click.option(
    "--path",
    "ballast_path",
    type=click.Path(path_type=Path),
    default=DEFAULT_BALLAST_PATH,
    show_default=True,
    help="Where the ballast lives (on the disk it protects).",
)
@click.option("--once", is_flag=True, help="Check once and exit, rather than watching.")
def main(ballast_path: Path, once: bool) -> None:
    measured = ballast_path.parent if ballast_path.parent.exists() else Path(".")

    def read_free_bytes() -> int:
        return read_disk_space(measured).free

    _check_and_report(ballast_path, read_free_bytes)
    if once:
        return
    stop = threading.Event()
    while not stop.wait(_POLL_SECONDS):
        _check_and_report(ballast_path, read_free_bytes)


def _check_and_report(ballast_path: Path, read_free_bytes: Callable[[], int]) -> None:
    try:
        action = keep_ballast(ballast_path, read_free_bytes)
    except OSError as e:
        click.echo(f"disk-ballast: could not check {ballast_path}: {e}", err=True)
        return
    if action is BallastAction.RELEASED:
        click.echo(
            f"disk-ballast: the disk is nearly full; released {BALLAST_BYTES // 1024**2} MiB",
            err=True,
        )
    elif action is BallastAction.RESTORED:
        click.echo(
            f"disk-ballast: the disk has room again; reserved {BALLAST_BYTES // 1024**2} MiB",
            err=True,
        )
