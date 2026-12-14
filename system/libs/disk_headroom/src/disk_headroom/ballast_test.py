from pathlib import Path

from disk_headroom.ballast import (
    MAX_RESTORE_COOLDOWN_SECONDS,
    RELEASE_BELOW_BYTES,
    RESTORE_ABOVE_BYTES,
    RESTORE_COOLDOWN_SECONDS,
    RESTORE_SUSTAINED_SECONDS,
    BallastAction,
    BallastState,
    FreeReading,
    keep_ballast,
)

_SIZE = 4096
_ROOM = FreeReading(free_bytes=RESTORE_ABOVE_BYTES + 1, is_trusted=True)
_FULL = FreeReading(free_bytes=RELEASE_BELOW_BYTES - 1, is_trusted=True)


def _keep(
    path: Path, reading: FreeReading, now: float, state: BallastState
) -> tuple[BallastAction, BallastState]:
    return keep_ballast(path, reading, now, state, ballast_bytes=_SIZE)


def _run(
    path: Path, reading: FreeReading, start: float, seconds: float, state: BallastState
) -> tuple[list[BallastAction], BallastState]:
    """Check every 10 s from ``start`` for ``seconds``, as the watcher does."""
    actions = []
    now = start
    while now <= start + seconds:
        action, state = _keep(path, reading, now, state)
        actions.append(action)
        now += 10
    return actions, state


def test_writes_it_only_after_room_has_lasted_the_whole_window(tmp_path: Path) -> None:
    ballast = tmp_path / "state" / "ballast.bin"

    actions, state = _run(
        ballast, _ROOM, 0, RESTORE_SUSTAINED_SECONDS - 10, BallastState()
    )
    assert BallastAction.RESTORED not in actions
    assert not ballast.exists()

    action, _ = _keep(ballast, _ROOM, RESTORE_SUSTAINED_SECONDS, state)
    assert action is BallastAction.RESTORED
    assert ballast.stat().st_size == _SIZE
    assert not (tmp_path / "state" / "ballast.bin.partial").exists()


def test_one_low_reading_restarts_the_window(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"
    _, state = _run(ballast, _ROOM, 0, RESTORE_SUSTAINED_SECONDS - 60, BallastState())
    _, state = _keep(
        ballast,
        FreeReading(free_bytes=RESTORE_ABOVE_BYTES, is_trusted=True),
        RESTORE_SUSTAINED_SECONDS - 50,
        state,
    )

    actions, _ = _run(
        ballast,
        _ROOM,
        RESTORE_SUSTAINED_SECONDS - 40,
        RESTORE_SUSTAINED_SECONDS - 20,
        state,
    )

    assert BallastAction.RESTORED not in actions


def test_releases_at_once_and_waits_an_hour_before_coming_back(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"
    ballast.write_bytes(b"x" * _SIZE)

    action, state = _keep(ballast, _FULL, 1000, BallastState())
    assert action is BallastAction.RELEASED
    assert not ballast.exists()

    actions, _ = _run(ballast, _ROOM, 1010, RESTORE_COOLDOWN_SECONDS - 20, state)
    assert BallastAction.RESTORED not in actions
    actions, _ = _run(ballast, _ROOM, 1010, RESTORE_COOLDOWN_SECONDS + 10, state)
    assert actions.count(BallastAction.RESTORED) == 1


def test_never_writes_it_back_on_an_untrusted_reading(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"
    stale = FreeReading(free_bytes=100 * 1024**3, is_trusted=False)

    actions, _ = _run(ballast, stale, 0, 2 * RESTORE_SUSTAINED_SECONDS, BallastState())

    assert set(actions) == {BallastAction.NONE}
    assert not ballast.exists()


def test_a_failed_write_backs_off_doubling_up_to_a_day(tmp_path: Path) -> None:
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("")
    ballast = blocked / "ballast.bin"
    state = BallastState(room_since=0)
    now = RESTORE_SUSTAINED_SECONDS
    waits = []
    for _ in range(8):
        action, state = _keep(ballast, _ROOM, now, state)
        assert action is BallastAction.RESTORE_FAILED
        waits.append(state.not_before - now)
        now = state.not_before + RESTORE_SUSTAINED_SECONDS
        state = state._replace(room_since=state.not_before)

    assert waits[:3] == [
        RESTORE_COOLDOWN_SECONDS,
        2 * RESTORE_COOLDOWN_SECONDS,
        4 * RESTORE_COOLDOWN_SECONDS,
    ]
    assert max(waits) == MAX_RESTORE_COOLDOWN_SECONDS


def test_leaves_a_present_ballast_alone_while_the_disk_has_some_room(
    tmp_path: Path,
) -> None:
    ballast = tmp_path / "ballast.bin"
    ballast.write_bytes(b"x" * _SIZE)

    action, _ = _keep(
        ballast,
        FreeReading(free_bytes=RELEASE_BELOW_BYTES, is_trusted=True),
        0,
        BallastState(),
    )

    assert action is BallastAction.NONE
    assert ballast.exists()


def test_the_ballast_is_random_so_compression_cannot_shrink_it(tmp_path: Path) -> None:
    ballast = tmp_path / "ballast.bin"
    _run(ballast, _ROOM, 0, RESTORE_SUSTAINED_SECONDS, BallastState())

    assert len(set(ballast.read_bytes())) > 200
