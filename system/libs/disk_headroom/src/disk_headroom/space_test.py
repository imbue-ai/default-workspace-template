import shutil
from pathlib import Path

import pytest

from disk_headroom.space import (
    HOST_DISKINFO_MAX_AGE_SECONDS,
    HostQuota,
    compute_disk_space,
    is_host_quota_stale,
    is_on_same_filesystem,
    read_disk_space,
)

_NOW = 1_793_250_000.0
_GIB = 1024**3
# Filesystems a test machine has beside its disk; which of them statfs tells apart from it varies by machine.
_OTHER_FILESYSTEM_CANDIDATES = (
    Path("/dev"),
    Path("/dev/shm"),
    Path("/proc"),
    Path("/sys"),
    Path("/run"),
)


def _write_diskinfo(path: Path, limit: int, used: int, published_at: float) -> None:
    # The fixed-width layout the cloud machine's publisher writes.
    path.write_text(
        f"QuotaLimitBytes: {limit:20d}\nQuotaUsedBytes: {used:20d}\nTimestamp: {int(published_at):15d}\n"
    )


def test_a_quota_with_less_room_than_the_disk_bounds_what_can_be_written(
    tmp_path: Path,
) -> None:
    diskinfo = tmp_path / ".host-diskinfo"
    _write_diskinfo(
        diskinfo,
        limit=41 * _GIB,
        used=41 * _GIB - 5 * 1024 * 1024,
        published_at=_NOW - 2,
    )

    space = read_disk_space(tmp_path, host_diskinfo=diskinfo, clock=lambda: _NOW)

    assert space.free == 5 * 1024 * 1024
    assert space.is_quota_bound
    assert space.used == 41 * _GIB - 5 * 1024 * 1024
    assert space.total == 41 * _GIB


def test_a_disk_with_less_room_than_the_quota_bounds_what_can_be_written(
    tmp_path: Path,
) -> None:
    # The quota leaves a terabyte more than this disk has free; some sandboxes
    # report exabytes free, so no fixed figure is safely larger.
    diskinfo = tmp_path / ".host-diskinfo"
    limit = 25 * _GIB + shutil.disk_usage(tmp_path).free + 1024**4
    _write_diskinfo(diskinfo, limit=limit, used=25 * _GIB, published_at=_NOW)

    space = read_disk_space(tmp_path, host_diskinfo=diskinfo, clock=lambda: _NOW)

    assert space.free == space.filesystem_free
    assert not space.is_quota_bound
    assert space.quota_free == limit - 25 * _GIB
    assert space.total == 25 * _GIB + space.free


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(None, id="no file"),
        pytest.param("QuotaLimitBytes: 1\nTimestamp: 1793250000\n", id="incomplete"),
        pytest.param(
            "QuotaLimitBytes: x\nQuotaUsedBytes: y\nTimestamp: z\n", id="garbled"
        ),
        pytest.param(
            "QuotaLimitBytes: \u00b2\nQuotaUsedBytes: 1\nTimestamp: 1793250000\n",
            id="digit int() cannot parse",
        ),
    ],
)
def test_without_a_complete_file_the_filesystem_figures_are_the_answer(
    tmp_path: Path, content: str | None
) -> None:
    diskinfo = tmp_path / ".host-diskinfo"
    if content is not None:
        diskinfo.write_text(content)

    space = read_disk_space(tmp_path, host_diskinfo=diskinfo, clock=lambda: _NOW)

    # Free space moves between two statfs calls on a busy disk; the size does not.
    assert space.total == shutil.disk_usage(tmp_path).total
    assert space.free == space.filesystem_free
    assert space.quota_free is None


@pytest.mark.parametrize(
    "used_when_published",
    [
        pytest.param(_GIB, id="roomy when last published"),
        pytest.param(10 * _GIB - 1, id="nearly full"),
    ],
)
def test_a_stale_file_reads_as_no_room_left(
    tmp_path: Path, used_when_published: int
) -> None:
    # A full quota stops the machine rewriting the file, which lives inside the quota; its last
    # figures predate whatever filled it, however roomy they were.
    diskinfo = tmp_path / ".host-diskinfo"
    _write_diskinfo(
        diskinfo,
        limit=10 * _GIB,
        used=used_when_published,
        published_at=_NOW - HOST_DISKINFO_MAX_AGE_SECONDS - 1,
    )

    space = read_disk_space(tmp_path, host_diskinfo=diskinfo, clock=lambda: _NOW)

    assert space.quota_free == 0
    assert space.free == 0


def test_a_path_on_another_filesystem_is_not_held_to_the_quota(tmp_path: Path) -> None:
    # /tmp in a workspace is a RAM disk the machine's quota does not cover; another
    # filesystem this machine has beside its disk stands in for it here.
    other_filesystem = next(
        (
            candidate
            for candidate in _OTHER_FILESYSTEM_CANDIDATES
            if candidate.is_dir() and not is_on_same_filesystem(candidate, tmp_path)
        ),
        None,
    )
    if other_filesystem is None:
        pytest.skip(
            f"none of {_OTHER_FILESYSTEM_CANDIDATES} is a filesystem statfs tells apart from {tmp_path}'s"
        )
    diskinfo = tmp_path / ".host-diskinfo"
    _write_diskinfo(diskinfo, limit=_GIB, used=_GIB, published_at=_NOW)

    space = read_disk_space(
        other_filesystem, host_diskinfo=diskinfo, clock=lambda: _NOW
    )

    assert space.quota_free is None
    assert space.free == space.filesystem_free


def test_a_quota_already_exceeded_leaves_nothing_to_write() -> None:
    space = compute_disk_space(
        100 * _GIB, 60 * _GIB, 40 * _GIB, HostQuota(limit=30 * _GIB, used=31 * _GIB)
    )

    assert space.free == 0
    assert space.is_quota_bound


def test_a_quota_file_that_stopped_being_rewritten_is_stale(tmp_path: Path) -> None:
    diskinfo = tmp_path / ".host-diskinfo"
    assert not is_host_quota_stale(diskinfo, _NOW)
    _write_diskinfo(diskinfo, limit=_GIB, used=0, published_at=_NOW)
    assert not is_host_quota_stale(diskinfo, _NOW)
    _write_diskinfo(
        diskinfo,
        limit=_GIB,
        used=0,
        published_at=_NOW - HOST_DISKINFO_MAX_AGE_SECONDS - 1,
    )
    assert is_host_quota_stale(diskinfo, _NOW)
