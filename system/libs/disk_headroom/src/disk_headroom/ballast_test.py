from pathlib import Path

from disk_headroom.ballast import BallastAction, keep_ballast

_SIZE = 4096


def _keep(path: Path, free_bytes: int) -> BallastAction:
    return keep_ballast(
        path,
        lambda: free_bytes,
        ballast_bytes=_SIZE,
        release_below_bytes=1000,
        restore_above_bytes=10_000,
    )


def test_writes_the_ballast_when_there_is_room(tmp_path: Path) -> None:
    ballast = tmp_path / "state" / "ballast.bin"

    assert _keep(ballast, free_bytes=50_000) is BallastAction.RESTORED
    assert ballast.stat().st_size == _SIZE
    assert not (tmp_path / "state" / "ballast.bin.partial").exists()


def test_releases_the_ballast_on_a_nearly_full_disk(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"
    _keep(ballast, free_bytes=50_000)

    assert _keep(ballast, free_bytes=500) is BallastAction.RELEASED
    assert not ballast.exists()


def test_waits_for_real_room_before_writing_it_back(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"

    assert _keep(ballast, free_bytes=5_000) is BallastAction.NONE
    assert not ballast.exists()


def test_leaves_a_present_ballast_alone_while_the_disk_has_some_room(
    tmp_path: Path,
) -> None:
    ballast = tmp_path / "ballast.bin"
    _keep(ballast, free_bytes=50_000)

    assert _keep(ballast, free_bytes=5_000) is BallastAction.NONE
    assert ballast.exists()


def test_the_ballast_is_random_so_compression_cannot_shrink_it(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"
    _keep(ballast, free_bytes=50_000)

    assert len(set(ballast.read_bytes())) > 200
