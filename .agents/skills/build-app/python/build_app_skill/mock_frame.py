"""Show a new app framed as a UI sketch until the real app takes its place, then take the frame down.

While an app built through ``build-app`` is still a sketch -- made-up content, or a
sample of real data, with only what the user asked to try working -- the user sees it
only inside the preview frame, a window titled "Sketch: <app>" that holds the app
in a pale frame with the user's two answers as buttons under it: "Looks good",
sent to the chat that put the sketch up, and "Request changes", which brings that chat
forward. The chat is the caller's (``MINDS_CHAT_ID``, else ``MNGR_AGENT_ID``) when the
frame first comes up, and stays the recorded one until the frame comes down. ``up``
frames the app's live program as the internal ``<name>-sketch`` app (nothing else is
booted: the frame shows the app the agent is editing), and re-registers the app itself
as internal and never stopped for want of a window: since only the frame has a window,
the shell would otherwise stop the app a minute after its own window count reached zero.
Both overrides on the app's own row last until its next registration from its manifest
alone, which its program makes on every start. Internal keeps both off the launcher, the
desktop (the shell draws no shortcut of an internal app) and every share surface, so a
sketch is only ever seen in the window this script opens. The app is internal by its own
manifest too, which the scaffold wrote that way and ``app_build.py go-real`` changes once
the real app takes the sketch's place, so it stays hidden between restarts as well; the
frame's override is what hides a sketch scaffolded before the manifest said so.
``status`` says whether a frame is up, since no app list shows a framed app.

The frame records its page and chat, so ``refresh`` needs only the app's name: while a
frame is up it frames the app again as recorded (booting the frame again only when it
is not still up and answering), hides it and keeps it running without a window again,
and reloads the mock window, which is what puts everything back after the app restarts
(run it after every ``verify_app.py --restart``, in the same call) or the workspace
reboots; with no frame up it reloads the app's own windows. ``up`` without ``--path``
keeps the current page too. ``rebuilding`` keeps the mock window up but puts a loading animation and
"Rebuilding based on your feedback" in place of the sketch and its buttons, so the user
never sees a sketch half-way through a change; ``refresh`` leaves that showing, and
``up --open`` ends it, the window loading the next round in place (or opening, if the
user closed it). ``finalizing`` puts the animation and "Finalizing your app" there instead,
for the time between the user accepting the sketch and the real app opening; it lasts
while the chat that ran it, or the worker building the app behind the sketch, is busy,
and says it stopped once neither is. ``ready-to-switch`` keeps the sketch on screen with
"Ready when you are" and a "Use the real app" button, which sends that message to the
sketch's chat, in place of its buttons: for a real app that is ready but must not
replace the sketch without the user's word. ``up`` ends either, as it ends a rebuild.
``down`` closes the mock window, removes the frame and the sketch's copy of the
user's own data (a fetched sample), and registers the
app from its manifest again, which keeps an app that never went real internal; for an
app that has since been removed it takes the frame down and leaves the registry alone.

Run from the repo root via ``uv run --no-sync``:

    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py up \\
        --app <name> [--path /page] [--open | --refresh]
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py refresh --app <name>
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py rebuilding --app <name>
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py finalizing --app <name>
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py ready-to-switch --app <name>
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py status --app <name>
    uv run --no-sync .agents/skills/build-app/python/build_app_skill/mock_frame.py down --app <name>

Exit codes:
    0  Success.
    1  ``up``: the frame's record could not be read, the path does not start with
       ``/``, the app has no manifest or is not registered, its registration could
       not be rewritten, the frame did not come up, or the window could not be
       opened or refreshed.
       ``refresh``: the frame's record could not be read, as ``up`` while a frame is
       up, else the app's windows could not be reloaded. ``rebuilding``,
       ``finalizing``, ``ready-to-switch``: no frame is up, or its record could not
       be read. ``status``: the frame's record could not be read. ``down``: the
       frame could not be torn down, or the app's registration could not be
       rewritten.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agents_shared import serve_isolated_instance
from agents_shared.preview_frame import FrameKind, PhaseRecord, RecordedPhase
from app_manifest.errors import ManifestLoadError, RegistryReadError
from app_registration import forward_port
from workspace_layout.agent_identity import chat_id_from_environment
from workspace_layout.cli import context_from_environment, run_layout_cli

from build_app_skill import scaffold_flask_lib
from build_app_skill.build_record import worker_agent_id

FRAME_SUFFIX = "-sketch"
# What the app's own registry row says while the frame is up: not an app to open (the
# frame is), and not stopped when no window shows it (the frame's window does).
FRAMED_APP_OVERRIDES: forward_port.ManifestOverrides = {
    # CLEANUP: drop "internal" (and ManifestOverrides' key for it) once no workspace can hold a
    # sketch scaffolded before its manifest declared ``internal = true``.
    "internal": True,
    "stop_when_no_windows": False,
}
# The phases whose window shows a loading animation in the sketch's place, so a reload of it would show nothing new.
_PHASES_IN_THE_SKETCHS_PLACE = (RecordedPhase.REBUILDING, RecordedPhase.FINALIZING)


class MockFrameError(Exception):
    """The app cannot be framed or put back: no manifest, not registered, or its row could not be read or rewritten."""


@dataclass(frozen=True)
class FramedApp:
    """The live app a frame shows: its name, its manifest, what users call it, and where it runs."""

    name: str
    manifest_path: Path
    display_name: str
    url: str


@dataclass(frozen=True)
class RecordedFrame:
    """What an app's frame was last booted with: the page it opens, and the chat its answer buttons act on (None
    for a frame booted outside a chat)."""

    inner_path: str
    chat_id: str | None


class Frames:
    """Indirection over the shared frame substrate, so tests can stand in for it."""

    def up(
        self,
        app: FramedApp,
        inner_path: str,
        chat_id: str | None,
        repo_root: Path,
    ) -> int:
        return serve_isolated_instance.frame(
            frame_name(app.name),
            repo_root,
            inner_service=app.name,
            frame_service_name=frame_name(app.name),
            title=app.display_name,
            kind=FrameKind.MOCK,
            inner_path=inner_path,
            chat_id=chat_id,
            runner=serve_isolated_instance.Runner(),
            registry=serve_isolated_instance.Registry(),
            http=serve_isolated_instance.HttpClient(),
            spawner=serve_isolated_instance.Spawner(),
        )

    def recorded(self, app_name: str, repo_root: Path) -> RecordedFrame | None:
        """The page and chat the app's frame was last booted with, or None when no frame is recorded."""
        try:
            record = serve_isolated_instance.read_frame(frame_name(app_name), repo_root)
        except serve_isolated_instance.InstanceError as exc:
            raise MockFrameError(str(exc)) from exc
        if record is None:
            return None
        return RecordedFrame(inner_path=record.inner_path, chat_id=record.chat_id)

    def record_phase(self, app_name: str, record: PhaseRecord, repo_root: Path) -> int:
        return serve_isolated_instance.record_phase(
            frame_name(app_name), repo_root, record
        )

    def clear_phase(self, app_name: str, repo_root: Path) -> bool:
        return serve_isolated_instance.clear_phase(frame_name(app_name), repo_root)

    def recorded_phase(self, app_name: str, repo_root: Path) -> RecordedPhase | None:
        return serve_isolated_instance.recorded_phase(frame_name(app_name), repo_root)

    def down(self, app_name: str, repo_root: Path) -> int:
        return serve_isolated_instance.down(
            frame_name(app_name),
            repo_root,
            runner=serve_isolated_instance.Runner(),
            registry=serve_isolated_instance.Registry(),
            desktops=serve_isolated_instance.Desktops(),
            close_windows=True,
        )


class Layout:
    """Indirection over ``workspace-layout``, so tests can record what would change on screen."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root

    def run(self, argv: Sequence[str]) -> int:
        """Run one ``workspace-layout`` op; its exit code (the command exits on a refusal)."""
        context = context_from_environment()
        try:
            return run_layout_cli(
                list(argv),
                context._replace(apps_file=self.repo_root / context.apps_file),
            )
        except SystemExit as exc:
            return exc.code if isinstance(exc.code, int) else 1

    def windows_of(
        self, app_name: str
    ) -> list[serve_isolated_instance.OpenWindow] | None:
        """The windows showing ``app_name`` on any desktop; None when the shell cannot be read."""
        try:
            return serve_isolated_instance.Desktops().windows_of([app_name])
        except serve_isolated_instance.InstanceError as exc:
            sys.stderr.write(f"mock frame: could not read the open windows: {exc}\n")
            return None


def frame_name(app_name: str) -> str:
    """The frame's service name: the app's own, marked as a mock, within the registry's cap."""
    room = forward_port.MAX_SERVICE_NAME_LENGTH - len(FRAME_SUFFIX)
    return f"{app_name[:room].rstrip('-')}{FRAME_SUFFIX}"


def find_app(app_name: str, repo_root: Path) -> FramedApp:
    """The registered app scaffolded as ``app_name``; raises MockFrameError when there is none."""
    # Imported here: it loads pydantic, which a refused or --help call need not pay for.
    from app_manifest.manifest import load_manifest

    manifest_path = (
        repo_root / "system" / "apps" / app_name.replace("-", "_") / "app.toml"
    )
    try:
        manifest = load_manifest(manifest_path, repo_root=repo_root)
    except ManifestLoadError as exc:
        raise MockFrameError(f"no app named {app_name!r} to frame: {exc}") from exc
    url = _registered_url(app_name, repo_root)
    if url is None:
        raise MockFrameError(
            f"{app_name!r} is not registered, so there is nothing running to frame; start "
            "it first (the scaffold's --start, or supervisorctl start)"
        )
    return FramedApp(
        name=app_name,
        manifest_path=manifest_path,
        display_name=str(manifest.display_name),
        url=url,
    )


def _registered_url(name: str, repo_root: Path) -> str | None:
    """The URL ``name`` is registered at, or None when it has no registry row; raises MockFrameError when the
    registry cannot be read."""
    # Imported here: it loads pydantic, which a refused or --help call need not pay for.
    from app_manifest.registry import read_registry

    try:
        rows = read_registry(forward_port.apps_file(repo_root))
    except RegistryReadError as exc:
        raise MockFrameError(str(exc)) from exc
    return next((str(row.url) for row in rows if row.name == name), None)


def _register(
    app: FramedApp, repo_root: Path, overrides: forward_port.ManifestOverrides | None
) -> None:
    try:
        forward_port.register_manifest(
            forward_port.apps_file(repo_root),
            app.manifest_path,
            app.url,
            overrides=overrides,
        )
    except forward_port.RegistryError as exc:
        raise MockFrameError(f"could not re-register {app.name!r}: {exc}") from exc


def _run_layout(layout: Layout, argv: Sequence[str]) -> int:
    """Run one ``workspace-layout`` op that shows the user something; 1, reported, when it fails."""
    if layout.run(argv) != 0:
        sys.stderr.write(
            f"mock frame: workspace-layout {' '.join(argv)} failed (see above).\n"
        )
        return 1
    return 0


def _frame(
    app_name: str,
    repo_root: Path,
    *,
    inner_path: str | None,
    caller_chat_id: str | None,
    frames: Frames,
) -> int:
    """Frame the app as a mock on ``inner_path`` (the recorded page when None, else ``/``), its answer buttons on
    the chat the frame recorded, else on ``caller_chat_id``. Refused from a git worktree, whose registry the
    workspace never reads."""
    if serve_isolated_instance.refuses_registering_from_a_worktree(
        repo_root, "mock frame", ""
    ):
        return 1
    recorded = frames.recorded(app_name, repo_root)
    chat_id = (
        recorded.chat_id
        if recorded is not None and recorded.chat_id
        else caller_chat_id
    )
    if inner_path is None:
        inner_path = recorded.inner_path if recorded is not None else "/"
    # Checked before the registry is touched: a frame failure restores the plain
    # registration, which would drop the overrides on an app an earlier run's frame
    # still shows.
    if not inner_path.startswith("/"):
        sys.stderr.write(
            f"mock frame: --path must start with '/', got {inner_path!r}.\n"
        )
        return 1
    app = find_app(app_name, repo_root)
    _register(app, repo_root, FRAMED_APP_OVERRIDES)
    if frames.up(app, inner_path, chat_id, repo_root) != 0:
        _register(app, repo_root, None)
        return 1
    return 0


def up(
    app_name: str,
    repo_root: Path,
    *,
    inner_path: str | None = None,
    surface: str | None = None,
    caller_chat_id: str | None = None,
    frames: Frames,
    layout: Layout,
) -> int:
    """Frame the app as a mock, put the frame back to the sketch and its answers (ending a rebuild, a finalizing or
    a wait for the switch), then open (``surface="open"``) or reload (``"refresh"``) its window.

    An ``inner_path`` left out is the one the app's frame was last booted with, else
    ``/``. The answer buttons act on the chat the frame recorded, else on
    ``caller_chat_id``, so a re-frame from anywhere else (a worker, a later restart)
    keeps them on the chat that made the sketch. A window already showing the frame
    loads the round in place, so ``open`` only raises it.
    """
    code = _frame(
        app_name,
        repo_root,
        inner_path=inner_path,
        caller_chat_id=caller_chat_id,
        frames=frames,
    )
    if code != 0:
        return code
    frames.clear_phase(app_name, repo_root)
    if surface is None:
        # A window already showing the frame loads the round in place, so there is nothing left to open.
        if not layout.windows_of(frame_name(app_name)):
            sys.stderr.write(
                f"mock frame up: open it with `uv run --no-sync workspace-layout open {frame_name(app_name)} --beside`.\n"
            )
        return 0
    if surface == "refresh":
        return _run_layout(layout, ["refresh", "--app", frame_name(app_name)])
    windows = layout.windows_of(frame_name(app_name))
    if windows:
        # A window id is looked up on the desktop the op names (else the user's current one), and the user is
        # brought to that desktop: the frame's window may be on a desktop they have since left.
        return _run_layout(
            layout, ["focus", windows[0].window_id, "--desktop", windows[0].desktop_id]
        )
    return _run_layout(layout, ["open", frame_name(app_name), "--beside"])


def refresh(app_name: str, repo_root: Path, *, frames: Frames, layout: Layout) -> int:
    """Reload what the user sees of the app: its mock frame while one is up, else its own windows.

    With a frame up, the app is framed again with its recorded page and chat (the frame
    booted again only when it is not still up and answering), hidden and kept running
    without a window again, so this is also what puts both back after the app restarts or
    the workspace reboots. A rebuild or a finalizing stays on screen and its window is not
    reloaded: the window loads the sketch again once ``up`` ends it.
    """
    recorded = frames.recorded(app_name, repo_root)
    if recorded is None:
        return _run_layout(layout, ["refresh", "--app", app_name])
    code = _frame(
        app_name,
        repo_root,
        inner_path=recorded.inner_path,
        caller_chat_id=None,
        frames=frames,
    )
    if (
        code != 0
        or frames.recorded_phase(app_name, repo_root) in _PHASES_IN_THE_SKETCHS_PLACE
    ):
        return code
    return _run_layout(layout, ["refresh", "--app", frame_name(app_name)])


def rebuilding(
    app_name: str,
    repo_root: Path,
    *,
    caller_chat_id: str | None,
    frames: Frames,
) -> int:
    """Show the mock window as being rebuilt by the chat ``caller_chat_id``, until ``up`` shows the next round.

    The window stays up, with a loading animation in the sketch's place and
    "Rebuilding based on your feedback" in its buttons' place; once that chat goes
    idle before ``up``, it says the rebuild stopped.
    """
    return _record_phase(
        app_name,
        repo_root,
        PhaseRecord(RecordedPhase.REBUILDING, chat_id=caller_chat_id),
        frames,
    )


def finalizing(
    app_name: str,
    repo_root: Path,
    *,
    caller_chat_id: str | None,
    worker_agent_id: str | None,
    frames: Frames,
) -> int:
    """Show the mock window as finalizing the app the user accepted, until ``down`` (or ``up``, for another round).

    The window stays up, with a loading animation in the sketch's place and
    "Finalizing your app" in its buttons' place, while the chat ``caller_chat_id`` or
    the worker ``worker_agent_id`` (the one building the real app, when there is one)
    is busy; once neither is, it says the work stopped.
    """
    return _record_phase(
        app_name,
        repo_root,
        PhaseRecord(
            RecordedPhase.FINALIZING,
            chat_id=caller_chat_id,
            worker_agent_id=worker_agent_id,
        ),
        frames,
    )


def ready_to_switch(app_name: str, repo_root: Path, *, frames: Frames) -> int:
    """Keep the sketch on screen with "Ready when you are" and a "Use the real app" button in its buttons' place.

    For a real app that is ready behind the sketch but replaces it only on the user's
    word; the button sends "Use the real app" to the chat that put the sketch up.
    """
    return _record_phase(
        app_name, repo_root, PhaseRecord(RecordedPhase.REAL_APP_READY), frames
    )


def _record_phase(
    app_name: str, repo_root: Path, record: PhaseRecord, frames: Frames
) -> int:
    if frames.recorded(app_name, repo_root) is None:
        sys.stderr.write(f"mock frame: no mock frame is up for {app_name!r}.\n")
        return 1
    return frames.record_phase(app_name, record, repo_root)


def status(app_name: str, repo_root: Path, *, frames: Frames) -> int:
    """Say whether the app is framed as a mock: ``framed`` or ``not framed``, on stdout.

    The frame is internal, as the framed app is, so no app list shows either while the
    app is a sketch; this is how a caller tells a framed app from an ordinary one.
    """
    is_framed = frames.recorded(app_name, repo_root) is not None
    sys.stdout.write("framed\n" if is_framed else "not framed\n")
    return 0


def remove_sketch_data(app_name: str, repo_root: Path) -> None:
    """Delete the sketch's copy of the user's own data (a fetched sample), which no sketch is left to show;
    says so when it cannot."""
    sketch_data = repo_root / scaffold_flask_lib.sketch_data_path(app_name)
    if not sketch_data.exists():
        return
    try:
        shutil.rmtree(sketch_data)
    except OSError as exc:
        sys.stderr.write(
            f"mock frame: could not delete the sketch's copy of the user's data ({exc}); "
            f"delete {sketch_data} by hand.\n"
        )


def down(app_name: str, repo_root: Path, *, frames: Frames) -> int:
    """Close the mock window, remove the frame and the sketch's copy of the user's data, and register the app
    from its manifest again.

    The frame comes down even when the app itself is gone (removed while still a mock);
    its registration is then left alone, since registering it would add it back. A
    frame still registered after a failed teardown (a window that could not be closed)
    still shows the app, which then keeps the frame's registration.
    """
    code = frames.down(app_name, repo_root)
    if code == 0:
        remove_sketch_data(app_name, repo_root)
    if code != 0 and _registered_url(frame_name(app_name), repo_root) is not None:
        sys.stderr.write(
            f"mock frame: the {frame_name(app_name)} frame is still up (see above), so "
            f"{app_name!r} is left as the frame registered it.\n"
        )
        return code
    try:
        app = find_app(app_name, repo_root)
    except MockFrameError as exc:
        sys.stderr.write(
            f"mock frame: the frame is down, but {app_name!r}'s registration is left as "
            f"it is: {exc}\n"
        )
        return code
    _register(app, repo_root, None)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Show a new app framed as a UI sketch, or take the frame down once the real app takes its place."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    up_parser = subparsers.add_parser(
        "up",
        help="Frame the app's live program as a mock, or re-frame it on a new page.",
    )
    up_parser.add_argument("--app", required=True, help="The app's registered name.")
    up_parser.add_argument(
        "--path",
        default=None,
        help="The page the frame opens the app on (default: the frame's current "
        "page, else /).",
    )
    surface = up_parser.add_mutually_exclusive_group()
    surface.add_argument(
        "--open", action="store_true", help="Open the mock window beside the chat."
    )
    surface.add_argument(
        "--refresh", action="store_true", help="Reload the open mock window."
    )

    refresh_parser = subparsers.add_parser(
        "refresh",
        help="Reload the app's mock frame (re-framing it as recorded) while one is "
        "up, else the app's own windows.",
    )
    refresh_parser.add_argument(
        "--app", required=True, help="The app's registered name."
    )

    rebuilding_parser = subparsers.add_parser(
        "rebuilding",
        help="Before you change the sketch: keep the mock window up but show a loading "
        "animation and 'Rebuilding based on your feedback' in place of the sketch and its buttons, "
        "until `up --open` shows the next round.",
    )
    rebuilding_parser.add_argument(
        "--app", required=True, help="The app's registered name."
    )

    finalizing_parser = subparsers.add_parser(
        "finalizing",
        help="The user accepted the sketch and the real app is not on screen yet: keep the "
        "mock window up but show a loading animation and 'Finalizing your app' in place of the "
        "sketch and its buttons, until `down`.",
    )
    finalizing_parser.add_argument(
        "--app", required=True, help="The app's registered name."
    )

    ready_to_switch_parser = subparsers.add_parser(
        "ready-to-switch",
        help="The real app is ready but waits for the user's word: keep the sketch on "
        "screen with 'Ready when you are' and a 'Use the real app' button in place of "
        "its buttons.",
    )
    ready_to_switch_parser.add_argument(
        "--app", required=True, help="The app's registered name."
    )

    status_parser = subparsers.add_parser(
        "status",
        help="Print 'framed' while the app is framed as a mock, else 'not framed'.",
    )
    status_parser.add_argument(
        "--app", required=True, help="The app's registered name."
    )

    down_parser = subparsers.add_parser(
        "down",
        help="Close the mock window and remove the frame, registering the app from its manifest again.",
    )
    down_parser.add_argument("--app", required=True, help="The app's registered name.")

    for subparser in (
        up_parser,
        refresh_parser,
        rebuilding_parser,
        finalizing_parser,
        ready_to_switch_parser,
        status_parser,
        down_parser,
    ):
        subparser.add_argument(
            "--repo-root",
            default=".",
            help="Path to the repository root (default: current directory).",
        )

    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()
    layout = Layout(repo_root)
    try:
        if args.command == "up":
            return up(
                args.app,
                repo_root,
                inner_path=args.path,
                surface="open" if args.open else "refresh" if args.refresh else None,
                caller_chat_id=chat_id_from_environment(),
                frames=Frames(),
                layout=layout,
            )
        if args.command == "refresh":
            return refresh(args.app, repo_root, frames=Frames(), layout=layout)
        if args.command == "rebuilding":
            return rebuilding(
                args.app,
                repo_root,
                caller_chat_id=chat_id_from_environment(),
                frames=Frames(),
            )
        if args.command == "finalizing":
            return finalizing(
                args.app,
                repo_root,
                caller_chat_id=chat_id_from_environment(),
                worker_agent_id=worker_agent_id(args.app, repo_root),
                frames=Frames(),
            )
        if args.command == "ready-to-switch":
            return ready_to_switch(args.app, repo_root, frames=Frames())
        if args.command == "status":
            return status(args.app, repo_root, frames=Frames())
        return down(args.app, repo_root, frames=Frames())
    except MockFrameError as exc:
        sys.stderr.write(f"mock frame: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
