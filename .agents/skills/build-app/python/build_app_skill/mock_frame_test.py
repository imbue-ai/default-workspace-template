"""Tests for ``mock_frame.py``.

The app's registry row is written by the real ``forward_port`` into a sandboxed
registry, since what the frame does to that row (hidden, kept running, everything
else untouched, and put back afterwards) is the behavior that matters. The frame
substrate and ``workspace-layout`` are stood in for by recorders, so no server is
booted and nothing reaches a shell.
"""

from __future__ import annotations

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from agents_shared.preview_frame import PhaseRecord, RecordedPhase
from agents_shared.serve_isolated_instance import OpenWindow
from agents_shared.testing import add_linked_worktree
from app_registration import forward_port

from build_app_skill import mock_frame, scaffold_flask_lib

_APP = "inbox-status"
_URL = "http://localhost:8081"
_ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M2 2h12v12H2z"/></svg>'


@dataclass(frozen=True)
class _FrameCall:
    app: mock_frame.FramedApp
    inner_path: str
    chat_id: str | None = None


@dataclass
class _RecordingFrames(mock_frame.Frames):
    up_code: int = 0
    down_code: int = 0
    ups: list[_FrameCall] = field(default_factory=list)
    downs: list[str] = field(default_factory=list)
    # The app's registry row as the frame saw it when it came up.
    row_at_up: dict[str, object] | None = None
    registry: Path | None = None
    # The frame's record, kept as the real substrate keeps it: written by a successful
    # boot or a failed re-frame, never by a failed first frame.
    current: mock_frame.RecordedFrame | None = None
    # The frame's recorded phase; None while it shows the sketch and its answers.
    phase: PhaseRecord | None = None

    def up(
        self,
        app: mock_frame.FramedApp,
        inner_path: str,
        chat_id: str | None,
        repo_root: Path,
    ) -> int:
        self.ups.append(_FrameCall(app, inner_path, chat_id))
        if self.registry is not None:
            self.row_at_up = _row(self.registry)
        if self.up_code == 0 or self.current is not None:
            self.current = mock_frame.RecordedFrame(
                inner_path=inner_path, chat_id=chat_id
            )
        return self.up_code

    def recorded(
        self, app_name: str, repo_root: Path
    ) -> mock_frame.RecordedFrame | None:
        return self.current

    def record_phase(self, app_name: str, record: PhaseRecord, repo_root: Path) -> int:
        self.phase = record
        return 0

    def clear_phase(self, app_name: str, repo_root: Path) -> bool:
        had_phase = self.phase is not None
        self.phase = None
        return had_phase

    def recorded_phase(self, app_name: str, repo_root: Path) -> RecordedPhase | None:
        return self.phase.phase if self.phase is not None else None

    def down(self, app_name: str, repo_root: Path) -> int:
        self.downs.append(app_name)
        self.current = None
        self.phase = None
        return self.down_code


@dataclass
class _RecordingLayout(mock_frame.Layout):
    repo_root: Path = Path(".")
    codes_by_verb: dict[str, int] = field(default_factory=dict)
    ops: list[list[str]] = field(default_factory=list)
    # The windows on the desktops, by the app they show; an op that opens one adds it, on ``desktop_id``.
    windows_by_app: dict[str, list[OpenWindow]] = field(default_factory=dict)
    desktop_id: str = "desk-1"

    def run(self, argv: Sequence[str]) -> int:
        self.ops.append(list(argv))
        if argv[0] == "open":
            self.windows_by_app.setdefault(argv[1], []).append(
                OpenWindow(f"win-{len(self.ops)}", argv[1], self.desktop_id)
            )
        return self.codes_by_verb.get(argv[0], 0)

    def windows_of(self, app_name: str) -> list[OpenWindow] | None:
        return list(self.windows_by_app.get(app_name, []))


def _scaffolded_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A scaffolded app that has not registered yet, and a sandboxed registry; the registry's path and the app's lib dir."""
    registry = tmp_path / "data" / ".state" / "apps.toml"
    monkeypatch.setenv(forward_port.ENV_APPS_FILE, str(registry))
    lib_dir = scaffold_flask_lib._write_lib(
        tmp_path, _APP, "inbox status dashboard", "Inbox status", [], _ICON, None, []
    )
    return registry, lib_dir


def _registered_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scaffolded app registered from its manifest, as its program does on start; the registry's path."""
    registry, lib_dir = _scaffolded_app(tmp_path, monkeypatch)
    forward_port.register_manifest(registry, lib_dir / "app.toml", _URL)
    return registry


def _row(registry: Path) -> dict[str, object]:
    rows = tomllib.loads(registry.read_text())["apps"]
    return next(row for row in rows if row["name"] == _APP)


def test_up_frames_the_running_app_hidden_and_kept_alive_and_opens_the_mock_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    plain_row = _row(registry)
    frames = _RecordingFrames(registry=registry)
    layout = _RecordingLayout()

    code = mock_frame.up(
        _APP,
        tmp_path,
        inner_path="/inbox",
        surface="open",
        frames=frames,
        layout=layout,
    )

    assert code == 0
    assert frames.ups == [
        _FrameCall(
            mock_frame.FramedApp(
                name=_APP,
                manifest_path=tmp_path
                / "system"
                / "apps"
                / "inbox_status"
                / "app.toml",
                display_name="Inbox status",
                url=_URL,
            ),
            "/inbox",
        )
    ]
    # The bare app was exempt from the no-window stop by the time the frame came up, and
    # nothing else on its row moved: its manifest already keeps it out of the launcher.
    assert frames.row_at_up is not None
    assert frames.row_at_up["internal"] is True
    assert frames.row_at_up == {**plain_row, "stop_when_no_windows": False}
    assert layout.ops == [["open", "inbox-status-sketch", "--beside"]]


def test_a_new_app_is_hidden_from_its_first_registration_through_every_restart_while_a_sketch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scaffold registers the app before its sketch is framed, and the app's program registers it again
    from its manifest alone on every start; neither may put it on a launcher, a desktop or a share surface."""
    registry, lib_dir = _scaffolded_app(tmp_path, monkeypatch)
    forward_port.register_manifest(registry, lib_dir / "app.toml", _URL)
    assert _row(registry)["internal"] is True

    assert (
        mock_frame.up(
            _APP, tmp_path, frames=_RecordingFrames(), layout=_RecordingLayout()
        )
        == 0
    )
    forward_port.register_manifest(registry, lib_dir / "app.toml", _URL)

    assert _row(registry)["internal"] is True


def test_a_sketch_scaffolded_before_its_manifest_declared_it_internal_is_hidden_while_framed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A workspace updated mid-build holds a sketch whose manifest never said ``internal``: the frame hides it,
    and taking the frame down registers it from that manifest again."""
    registry, lib_dir = _scaffolded_app(tmp_path, monkeypatch)
    manifest = lib_dir / "app.toml"
    manifest.write_text(
        "".join(
            line
            for line in manifest.read_text().splitlines(keepends=True)
            if not line.startswith("internal =")
        )
    )
    forward_port.register_manifest(registry, manifest, _URL)
    assert "internal" not in _row(registry)
    frames = _RecordingFrames()

    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0
    assert _row(registry)["internal"] is True

    assert mock_frame.down(_APP, tmp_path, frames=frames) == 0
    assert "internal" not in _row(registry)


def test_up_with_refresh_reloads_the_mock_window_rather_than_opening_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _registered_app(tmp_path, monkeypatch)
    layout = _RecordingLayout()

    code = mock_frame.up(
        _APP,
        tmp_path,
        surface="refresh",
        frames=_RecordingFrames(),
        layout=layout,
    )

    assert code == 0
    assert layout.ops == [["refresh", "--app", "inbox-status-sketch"]]


def test_up_alone_says_how_to_open_the_window_only_when_none_shows_the_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _registered_app(tmp_path, monkeypatch)
    layout = _RecordingLayout()

    assert mock_frame.up(_APP, tmp_path, frames=_RecordingFrames(), layout=layout) == 0
    assert "workspace-layout open inbox-status-sketch" in capsys.readouterr().err

    # A later round, with the window open: it loads the round in place, and a hint to open it would mislead.
    layout.run(["open", "inbox-status-sketch", "--beside"])
    assert mock_frame.up(_APP, tmp_path, frames=_RecordingFrames(), layout=layout) == 0
    assert capsys.readouterr().err == ""


def test_a_frame_that_does_not_come_up_leaves_the_apps_row_as_its_manifest_wrote_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    plain_row = _row(registry)
    layout = _RecordingLayout()

    code = mock_frame.up(
        _APP,
        tmp_path,
        surface="open",
        frames=_RecordingFrames(up_code=1),
        layout=layout,
    )

    assert code == 1
    assert _row(registry) == plain_row
    assert layout.ops == []


def test_up_from_a_git_worktree_says_to_frame_from_the_live_checkout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The worktree's own registry lacks the live app, so the reason must be the worktree,
    not an app that is not registered."""
    live = tmp_path / "live"
    worktree = tmp_path / "worktree"
    add_linked_worktree(live, worktree)
    frames = _RecordingFrames()

    code = mock_frame.up(_APP, worktree, frames=frames, layout=_RecordingLayout())

    assert code == 1
    assert frames.ups == []
    err = capsys.readouterr().err
    assert f"Pass --repo-root {live.resolve()}" in err
    assert "not registered" not in err


def test_up_refuses_an_app_that_is_not_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _scaffolded_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()

    with pytest.raises(mock_frame.MockFrameError, match="not registered"):
        mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout())

    assert frames.ups == []


def test_a_refused_rerun_leaves_the_frame_from_the_earlier_run_in_charge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0
    framed_row = _row(registry)

    code = mock_frame.up(
        _APP,
        tmp_path,
        inner_path="inbox",
        frames=frames,
        layout=_RecordingLayout(),
    )

    assert code == 1
    assert len(frames.ups) == 1
    # Still out of the launcher and kept running: the earlier frame's window shows it.
    assert _row(registry) == framed_row


def test_refresh_after_a_restart_reframes_with_the_recorded_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker that never framed the app, or the agent after a ``verify_app --restart``
    (whose registration dropped the frame's overrides), reloads the mock with the app's name alone."""
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames(registry=registry)
    assert (
        mock_frame.up(
            _APP,
            tmp_path,
            inner_path="/inbox",
            surface="open",
            frames=frames,
            layout=_RecordingLayout(),
        )
        == 0
    )
    framed_row = _row(registry)
    forward_port.register_manifest(
        registry, tmp_path / "system" / "apps" / "inbox_status" / "app.toml", _URL
    )
    layout = _RecordingLayout()

    code = mock_frame.refresh(_APP, tmp_path, frames=frames, layout=layout)

    assert code == 0
    assert [call.inner_path for call in frames.ups] == ["/inbox", "/inbox"]
    assert _row(registry) == framed_row
    assert layout.ops == [["refresh", "--app", "inbox-status-sketch"]]


def test_refresh_with_no_frame_up_reloads_the_apps_own_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    plain_row = _row(registry)
    frames = _RecordingFrames()
    layout = _RecordingLayout()

    code = mock_frame.refresh(_APP, tmp_path, frames=frames, layout=layout)

    assert code == 0
    assert frames.ups == []
    assert layout.ops == [["refresh", "--app", _APP]]
    assert _row(registry) == plain_row


def test_up_without_a_path_keeps_the_frames_page_and_a_first_frame_opens_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()

    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0
    assert (
        mock_frame.up(
            _APP,
            tmp_path,
            inner_path="/archive",
            frames=frames,
            layout=_RecordingLayout(),
        )
        == 0
    )
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0

    assert [call.inner_path for call in frames.ups] == ["/", "/archive", "/archive"]


def test_the_answer_buttons_stay_on_the_chat_that_first_put_the_sketch_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-frame from elsewhere (a worker restarting the app, another chat) must not move
    "Looks good" to a chat that is not iterating on the sketch; once the frame
    is down, the next sketch answers to whoever puts it up."""
    _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()
    layout = _RecordingLayout()

    assert (
        mock_frame.up(
            _APP,
            tmp_path,
            surface="open",
            caller_chat_id="chat-a",
            frames=frames,
            layout=layout,
        )
        == 0
    )
    assert (
        mock_frame.up(
            _APP,
            tmp_path,
            caller_chat_id="worker-b",
            frames=frames,
            layout=layout,
        )
        == 0
    )
    assert mock_frame.refresh(_APP, tmp_path, frames=frames, layout=layout) == 0
    assert mock_frame.down(_APP, tmp_path, frames=frames) == 0
    assert (
        mock_frame.up(
            _APP,
            tmp_path,
            caller_chat_id="chat-c",
            frames=frames,
            layout=layout,
        )
        == 0
    )

    assert [call.chat_id for call in frames.ups] == [
        "chat-a",
        "chat-a",
        "chat-a",
        "chat-c",
    ]


def test_a_rebuild_keeps_the_window_up_and_the_next_round_loads_in_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the agent changes the sketch the window stays up showing the rebuild, restarts
    along the way leave that showing, and the next round comes back in the same window with
    the same page and chat without being told them."""
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames(registry=registry)
    layout = _RecordingLayout()
    assert (
        mock_frame.up(
            _APP,
            tmp_path,
            inner_path="/inbox",
            surface="open",
            caller_chat_id="chat-a",
            frames=frames,
            layout=layout,
        )
        == 0
    )
    assert layout.ops == [["open", "inbox-status-sketch", "--beside"]]
    framed_row = _row(registry)

    assert (
        mock_frame.rebuilding(_APP, tmp_path, caller_chat_id="chat-b", frames=frames)
        == 0
    )
    assert frames.phase == PhaseRecord(RecordedPhase.REBUILDING, chat_id="chat-b")
    # A restart while rebuilding (``verify_app --restart && mock_frame refresh``) re-frames the
    # app, but the window is left showing the rebuild rather than reloaded on a half-made sketch.
    forward_port.register_manifest(
        registry, tmp_path / "system" / "apps" / "inbox_status" / "app.toml", _URL
    )
    assert mock_frame.refresh(_APP, tmp_path, frames=frames, layout=layout) == 0
    assert _row(registry) == framed_row
    assert frames.recorded_phase(_APP, tmp_path) is RecordedPhase.REBUILDING
    assert layout.ops == [["open", "inbox-status-sketch", "--beside"]]
    assert frames.downs == []

    # The user moved to another desktop meanwhile: the window is raised on its own one.
    layout.desktop_id = "desk-2"
    assert (
        mock_frame.up(_APP, tmp_path, surface="open", frames=frames, layout=layout) == 0
    )
    assert frames.phase is None
    assert layout.ops[-1] == ["focus", "win-1", "--desktop", "desk-1"]
    assert len(layout.ops) == 2
    assert frames.ups[-1].inner_path == "/inbox"
    assert frames.ups[-1].chat_id == "chat-a"


def test_the_next_round_opens_a_window_again_when_the_user_closed_it_during_the_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()
    layout = _RecordingLayout()
    assert (
        mock_frame.up(_APP, tmp_path, surface="open", frames=frames, layout=layout) == 0
    )
    assert (
        mock_frame.rebuilding(_APP, tmp_path, caller_chat_id=None, frames=frames) == 0
    )
    layout.windows_by_app.clear()

    assert (
        mock_frame.up(_APP, tmp_path, surface="open", frames=frames, layout=layout) == 0
    )

    assert layout.ops[-1] == ["open", "inbox-status-sketch", "--beside"]
    assert frames.phase is None


def test_a_phase_needs_a_frame_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()

    assert (
        mock_frame.rebuilding(_APP, tmp_path, caller_chat_id="chat-a", frames=frames)
        == 1
    )
    assert (
        mock_frame.finalizing(
            _APP,
            tmp_path,
            caller_chat_id="chat-a",
            worker_agent_id=None,
            frames=frames,
        )
        == 1
    )
    assert mock_frame.ready_to_switch(_APP, tmp_path, frames=frames) == 1
    assert frames.phase is None


def test_finalizing_names_the_lead_and_the_worker_and_a_restart_leaves_it_showing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between the user's yes and the real app opening, the window shows the app being finalized for as long
    as the lead or its worker is busy; the restart that brings the real app up must not reload it."""
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames(registry=registry)
    layout = _RecordingLayout()
    assert (
        mock_frame.up(_APP, tmp_path, surface="open", frames=frames, layout=layout) == 0
    )

    assert (
        mock_frame.finalizing(
            _APP,
            tmp_path,
            caller_chat_id="chat-a",
            worker_agent_id="agent-w",
            frames=frames,
        )
        == 0
    )
    assert frames.phase == PhaseRecord(
        RecordedPhase.FINALIZING, chat_id="chat-a", worker_agent_id="agent-w"
    )
    forward_port.register_manifest(
        registry, tmp_path / "system" / "apps" / "inbox_status" / "app.toml", _URL
    )
    assert mock_frame.refresh(_APP, tmp_path, frames=frames, layout=layout) == 0

    assert frames.recorded_phase(_APP, tmp_path) is RecordedPhase.FINALIZING
    assert layout.ops == [["open", "inbox-status-sketch", "--beside"]]


def test_a_held_real_app_keeps_the_sketch_on_screen_until_the_next_round_or_the_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sketch stays visible while the real app waits for the user's word, so a restart reloads its window
    like any round's; a further round puts the plain sketch and its answers back."""
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames(registry=registry)
    layout = _RecordingLayout()
    assert (
        mock_frame.up(_APP, tmp_path, surface="open", frames=frames, layout=layout) == 0
    )

    assert mock_frame.ready_to_switch(_APP, tmp_path, frames=frames) == 0
    assert frames.phase == PhaseRecord(RecordedPhase.REAL_APP_READY)
    assert mock_frame.refresh(_APP, tmp_path, frames=frames, layout=layout) == 0
    assert layout.ops[-1] == ["refresh", "--app", "inbox-status-sketch"]
    assert frames.recorded_phase(_APP, tmp_path) is RecordedPhase.REAL_APP_READY

    assert (
        mock_frame.up(_APP, tmp_path, surface="open", frames=frames, layout=layout) == 0
    )
    assert frames.phase is None


def test_down_removes_the_frame_and_restores_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    plain_row = _row(registry)
    frames = _RecordingFrames()
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0

    code = mock_frame.down(_APP, tmp_path, frames=frames)

    assert code == 0
    assert frames.downs == [_APP]
    assert _row(registry) == plain_row


def test_down_deletes_the_sketchs_copy_of_the_users_data_only_once_the_frame_is_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sketch over fetched data keeps a copy of the user's sample for as long as it is shown; a dropped
    idea must not leave that copy behind, and a frame still up still needs it."""
    _registered_app(tmp_path, monkeypatch)
    sample = tmp_path / "data" / ".apps" / _APP / "sketch-data" / "sample.json"
    sample.parent.mkdir(parents=True)
    sample.write_text("{}")

    assert mock_frame.down(_APP, tmp_path, frames=_RecordingFrames(down_code=1)) == 1
    assert sample.is_file()

    assert mock_frame.down(_APP, tmp_path, frames=_RecordingFrames()) == 0
    assert not sample.parent.exists()


def test_down_restores_the_app_even_when_the_frame_will_not_come_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    plain_row = _row(registry)
    frames = _RecordingFrames(down_code=1)
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0

    code = mock_frame.down(_APP, tmp_path, frames=frames)

    assert code == 1
    assert _row(registry) == plain_row


def test_down_keeps_the_app_hidden_while_a_refused_frame_is_still_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A teardown refused under a window it could not close leaves the frame showing the app."""
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames(down_code=1)
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0
    framed_row = _row(registry)
    forward_port.register(
        registry,
        mock_frame.frame_name(_APP),
        "http://127.0.0.1:9",
        is_icon_declined=True,
    )

    code = mock_frame.down(_APP, tmp_path, frames=frames)

    assert code == 1
    assert _row(registry) == framed_row
    assert framed_row["internal"] is True


def test_down_takes_the_frame_down_for_an_app_removed_while_still_a_mock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    registry = _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=_RecordingLayout()) == 0
    forward_port.remove(registry, _APP)

    code = mock_frame.down(_APP, tmp_path, frames=frames)

    assert code == 0
    assert frames.downs == [_APP]
    rows = tomllib.loads(registry.read_text()).get("apps", [])
    assert [row["name"] for row in rows] == []
    assert "is not registered" in capsys.readouterr().err


def test_the_frames_service_name_stays_within_the_registry_cap() -> None:
    # The longest app name there can be, cut where the suffix would follow a hyphen.
    long_app_name = "monthly-engineering-sync-reviews"
    assert len(long_app_name) == forward_port.MAX_SERVICE_NAME_LENGTH

    service_name = mock_frame.frame_name(long_app_name)

    assert forward_port.validate_service_name(service_name) is None
    assert service_name == "monthly-engineering-sync-sketch"
    assert mock_frame.frame_name(_APP) == "inbox-status-sketch"


def test_status_says_framed_only_between_up_and_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _registered_app(tmp_path, monkeypatch)
    frames = _RecordingFrames()
    layout = _RecordingLayout()

    def status() -> str:
        assert mock_frame.status(_APP, tmp_path, frames=frames) == 0
        return capsys.readouterr().out

    assert status() == "not framed\n"
    assert mock_frame.up(_APP, tmp_path, frames=frames, layout=layout) == 0
    capsys.readouterr()
    assert status() == "framed\n"
    assert (
        mock_frame.rebuilding(_APP, tmp_path, caller_chat_id="chat-a", frames=frames)
        == 0
    )
    assert status() == "framed\n"
    assert mock_frame.down(_APP, tmp_path, frames=frames) == 0
    capsys.readouterr()
    assert status() == "not framed\n"
