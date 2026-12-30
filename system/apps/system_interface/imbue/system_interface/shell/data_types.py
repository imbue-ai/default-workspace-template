from collections.abc import Mapping
from collections.abc import Sequence
from typing import Annotated
from typing import Final
from typing import Literal

from app_manifest.manifest import LocationScope
from app_manifest.manifest import OPEN_LAUNCH_PATH_ID
from app_manifest.manifest import Pin
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.primitives import LaunchPathValue
from app_manifest.registry import RegistryLaunchPath
from app_manifest.registry import RegistryRow
from onboarding_activity.items import OnboardingItem
from pydantic import AwareDatetime
from pydantic import ConfigDict
from pydantic import Field
from pydantic import RootModel
from pydantic import model_validator
from workspace_layout.answers import InventoryApp
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import IfPresent
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import ShowOutcome
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPage
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import DesktopLayoutView
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import DesktopView
from workspace_layout.records import ShortcutTarget
from workspace_layout.records import ShortcutView
from workspace_layout.records import StoredWindowPath
from workspace_layout.records import Window
from workspace_layout.records import WindowPlacement
from workspace_layout.records import WindowView
from workspace_themes.primitives import ThemeId

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.app_theming import theming_of
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.errors import RefusalKind
from imbue.system_interface.shell.primitives import GettingStartedActionKind
from imbue.system_interface.shell.primitives import LaunchTargetKind
from imbue.system_interface.shell.primitives import OnboardingActivityKind
from imbue.system_interface.shell.primitives import PageId
from imbue.system_interface.shell.primitives import ReportId
from imbue.system_interface.shell.primitives import SaveId
from imbue.system_interface.shell.primitives import TourOutcome
from imbue.system_interface.shell.primitives import TourTrigger
from imbue.system_interface.shell.primitives import WindowInputKind


class ClientShownRequest(FrozenModel):
    """The body of ``POST /api/clients/<client_id>/shown``: the window the client now shows, or None for home."""

    window_id: WindowId | None = Field(description="The window shown, or None for the home grid")


class UserRecord(FrozenModel):
    """What the shell keeps about one signed-in visitor: the desktop made for them (desktop plan section 3.10)."""

    user_id: UserId = Field(description="The account's user id, as the identity header carries it")
    desktop_id: DesktopId = Field(description="The desktop made for the user, where their new clients land")
    desktop_name: str = Field(
        description="That desktop's name as of the user's last arrival, for the notice when it is gone"
    )
    email: str | None = Field(default=None, description="The verified email as of the user's last arrival")
    display_name: str | None = Field(default=None, description="The display name as of the user's last arrival")
    last_seen: AwareDatetime = Field(description="When a client of the user last arrived")


class GrantedIdentity(FrozenModel):
    """What the Imbue Studio desktop recorded of one granted account when it saved the grants: the address and name
    it resolved the grant from, so the roster can name a person who has not arrived yet (the multiplayer spec,
    section 4.2). Cross-version data from another program, so a field this build does not know is ignored."""

    model_config = ConfigDict(extra="ignore")

    email: str | None = Field(default=None, description="The account's verified email as the desktop last saw it")
    display_name: str | None = Field(default=None, description="The account's display name as the desktop last saw it")


class AppInventoryEntry(FrozenModel):
    """One app of the inventory: its registry row and whether it runs."""

    row: RegistryRow = Field(description="The registry row, validated on read")
    is_running: bool = Field(description="Derived from supervisord or a TCP probe, never stored")

    @property
    def display_name(self) -> str:
        """What users call the app: its declared display name, else its name."""
        return str(self.row.display_name) if self.row.display_name is not None else str(self.row.name)


@pure
def stoppable_program_of(entry: AppInventoryEntry, entries: Sequence[AppInventoryEntry]) -> str | None:
    """The supervised program the workspace may stop, start, park, and wake for this app, or None: an app with no
    program, a critical app, and any row inside a critical app's program are never acted on (desktop contracts.md
    section 5.1)."""
    program = entry.row.program or ""
    if not program or entry.row.critical:
        return None
    if any(other.row.critical and other.row.program == program for other in entries):
        return None
    return program


@pure
def app_view(entry: AppInventoryEntry, share_domain: str | None, theming_off: frozenset[AppName]) -> InventoryApp:
    """The ``app`` object of desktop contracts.md section 5.5; ``share_domain`` is the domain the workspace was last
    shared under, if it ever was, on which an app with a label has an address."""
    row = entry.row
    return InventoryApp(
        name=row.name,
        display_name=entry.display_name,
        icon=row.icon or "",
        label=row.label,
        url=row.url,
        internal=row.internal,
        system=row.system,
        program=row.program or "",
        critical=row.critical,
        stop_when_no_windows=row.stop_when_no_windows,
        uses_microphone=row.uses_microphone,
        launch_paths=effective_launch_paths(row),
        default_shortcuts=row.default_shortcuts,
        launcher_rank=row.launcher_rank,
        pin=row.pin,
        window=row.window,
        message_handlers=row.message_handlers,
        is_running=entry.is_running,
        share_url=f"https://{row.label}.{share_domain}/" if share_domain is not None and row.label else None,
        theming=theming_of(row, theming_off),
    )


class AppPin(FrozenModel):
    """A registered app's pin: the app, and the table its manifest declares (pinned-taskbar-entries plan section 3.1)."""

    app: AppName = Field(description="The pinned app")
    pin: Pin = Field(description="The pin as the registry row carries it")


class ClientStateReport(FrozenModel):
    """The inbound ``client_state`` WebSocket message (desktop contracts.md section 6)."""

    client_id: ClientId = Field(description="The reporting client")
    active_desktop: DesktopId = Field(description="The desktop the client is on now")
    previous_desktop: str = Field(
        default="",
        description="The desktop the window left, empty when the report names none (a connect, a landing, or a "
        "following report)",
    )
    report_id: ReportId | None = Field(
        default=None,
        description="The window's id for a report that moves the client, echoed on the broadcast it causes; None for a "
        "following report",
    )
    is_following: bool = Field(
        default=False,
        description="Whether the window only followed the client's stored desktop (pushed, or read on a reconnect): "
        "the connection is registered on it and the record is not moved",
    )
    page_id: PageId = Field(description="The reporting page's id, which tells its own desktop moves from the others'")
    revision: int | None = Field(
        default=None,
        ge=0,
        description="For a report that moves the client, the newest desktop revision the page had heard when it made "
        "the report; None for a following report",
    )

    @model_validator(mode="after")
    def _check_revision_named_for_a_move(self) -> "ClientStateReport":
        if self.is_following != (self.revision is None):
            raise InvalidShellValueError("a client_state report names a revision exactly when it moves the client")
        return self


class PopOutStateReport(FrozenModel):
    """The inbound ``client_state`` WebSocket message of a pop-out's page (desktop contracts.md section 6): the
    client it belongs to, and no desktop, since the client's active desktop is its main window's."""

    client_id: ClientId = Field(description="The client the pop-out belongs to")
    is_pop_out: Literal[True] = Field(description="Marks the report as a pop-out's")


class ClientReportOutcome(FrozenModel):
    """What recording a ``client_state`` report came to: the record, whether its active desktop moved, and whether
    the report was superseded."""

    record: ClientRecord = Field(description="The client record as written")
    is_active_desktop_changed: bool = Field(
        description="Whether the stored active desktop differs from before the report"
    )
    is_superseded: bool = Field(
        default=False,
        description="Whether the report was made before a move its page had not heard of, and so recorded nothing",
    )


# The desktop model (desktop-interface contracts.md sections 4 and 5)


# The launch path every app that declares none has, at its root, synthesized by the shell (desktop
# contracts.md section 2). Its ``label`` is the app's display name, filled in by
# ``effective_launch_paths``: the row stands in a list beside rows an app labelled for itself, where
# a verb reads as a different KIND of row rather than as the same row with a word in front of it.
OPEN_LAUNCH_PATH_VALUE: Final[LaunchPathValue] = LaunchPathValue("/")


@pure
def effective_launch_paths(row: RegistryRow) -> tuple[RegistryLaunchPath, ...]:
    """The launch paths an app offers: its declared ones, or the synthesized ``open`` when it declares none."""
    if row.launch_paths:
        return row.launch_paths
    display = str(row.display_name) if row.display_name is not None else str(row.name)
    return (
        RegistryLaunchPath(id=OPEN_LAUNCH_PATH_ID, label=NonEmptyStr(display), path=OPEN_LAUNCH_PATH_VALUE, params=()),
    )


class DesktopsDocument(FrozenModel):
    """The whole of ``desktops.json``."""

    version: int = Field(description="The file format version")
    desktops: tuple[Desktop, ...] = Field(
        description="Every desktop, in display order (creation order, as the order route rearranged it); the first is "
        "the fallback"
    )


class DesktopThemesDocument(FrozenModel):
    """The whole of ``desktop_themes.json``: the workspace's default theme, and the desktops that wear another
    (docs/system/blueprint/workspace-themes/, section 5.2).

    Kept beside ``desktops.json`` rather than in it: a shell from before themes still reads that file, and its
    records refuse a key they do not know.
    """

    version: int = Field(description="The file format version")
    default: ThemeId | None = Field(description="The workspace's default theme; none wears the standard one")
    desktops: dict[DesktopId, ThemeId] = Field(description="Each desktop that wears its own theme, by desktop id")


class ThemeChoices(FrozenModel):
    """What the workspace and its desktops chose to wear, as stored; availability is the catalog's to judge."""

    default: ThemeId | None = Field(description="The workspace's default theme; none wears the standard one")
    theme_by_desktop_id: dict[DesktopId, ThemeId] = Field(description="Each desktop that wears its own theme")


class ShortcutsDocument(FrozenModel):
    """The whole of ``shortcuts.json``: every person's shortcuts (the per-person desktop icons plan).

    Kept beside ``desktops.json`` rather than in it: a shell from before per-person shortcuts still reads that file
    after a rollback, and its records refuse a key they do not know.
    """

    version: int = Field(description="The file format version")
    people: dict[ParticipantKey, tuple[DesktopShortcut, ...]] = Field(
        description="Each person's shortcuts, at most one per (app, launch), in insertion order: under ``owner`` for "
        "the workspace owner, else under the person's own key"
    )


class ShortcutsChangeOutcome(FrozenModel):
    """What an edit over every person's shortcuts that may change nothing came to."""

    lists: dict[ParticipantKey, tuple[DesktopShortcut, ...]] = Field(description="Every person's list after the edit")
    is_written: bool = Field(description="Whether the edit changed a list and the file was written")


class ShortcutsEditOutcome(FrozenModel):
    """What an edit of one person's shortcuts that may change nothing came to."""

    shortcuts: tuple[DesktopShortcut, ...] = Field(description="The person's list after the edit")
    is_written: bool = Field(description="Whether the edit changed the list and the file was written")


class ShortcutNames(FrozenModel):
    """What a shortcut's app and launch path were called while the app was registered."""

    app: AppName = Field(description="The app the shortcut runs")
    launch: LaunchPathId = Field(description="The launch path it runs")
    app_display_name: str = Field(description="The app's display name")
    launch_label: str = Field(description="The launch path's label")


class ShortcutNamesDocument(FrozenModel):
    """The whole of ``shortcut_names.json``: what each shortcut in somebody's list was called while its app was
    registered. Kept in a file of its own rather than on the shortcut records: a shell a rollback can put back
    refuses a record with a key it does not know."""

    version: int = Field(description="The file format version")
    shortcuts: tuple[ShortcutNames, ...] = Field(description="One entry per shortcut target, sorted by app and launch")


class DefaultShortcutsOfferedDocument(FrozenModel):
    """The whole of ``default_shortcuts_offered.json``: the default shortcuts the shell has offered."""

    version: int = Field(description="The file format version")
    targets: tuple[ShortcutTarget, ...] = Field(
        description="The target of every default shortcut the shell has put in a person's list or found there, sorted"
    )


# CLEANUP: drop ``AppsOfferedDocument`` and its read in ``ShortcutStore._read_offered_unlocked`` once every workspace
# has taken the release after minds-v0.10.0; the first shell read after that update rewrites the record.
class AppsOfferedDocument(FrozenModel):
    """``default_shortcuts_offered.json`` as it was while an app had at most one default shortcut: the apps offered."""

    version: int = Field(description="The file format version")
    apps: tuple[AppName, ...] = Field(description="Every app whose one default shortcut the shell had offered")


class PlacementsSaveRequest(FrozenModel):
    """The body of ``POST /api/placements/<desktop_id>`` (desktop contracts.md section 5.4)."""

    client_id: ClientId = Field(description="The saving client")
    save_id: SaveId = Field(description="The save id the window minted, echoed in the placements_updated broadcast")
    base_updated_at: AwareDatetime | None = Field(
        default=None,
        description="The updated_at of the layout the window last fetched or saved; None for one only seen empty",
    )
    placements: tuple[WindowPlacement, ...] = Field(description="The whole layout, back to front")


# The oldest input age a heartbeat may report: a page's age is at most its own lifetime, and the bound keeps the
# moment the shell stamps from it inside what a datetime can hold (an age of Infinity or 1e300 would overflow).
MAX_INPUT_AGE_SECONDS: Final[float] = 100 * 365 * 24 * 60 * 60


class WindowInputReport(FrozenModel):
    """One window a shell page's heartbeat reports a person's input in (the app-usage-signals spec, section 6.3)."""

    window_id: WindowId = Field(description="The window whose page reported")
    app: AppName = Field(description="The window's app as the page knows it; the desktop's record wins when it exists")
    kind: WindowInputKind = Field(
        default=WindowInputKind.INPUT,
        description="The page's own report, or focus landing in a page that reports none",
    )
    input_age_seconds: Annotated[float, Field(ge=0, le=MAX_INPUT_AGE_SECONDS)] | None = Field(
        default=None,
        description="For an input report, or a focus that reached the window, how many seconds before the heartbeat "
        "the newest was; absent from a page from before the age was sent, and for any other focus",
    )
    is_reached: bool = Field(
        default=False,
        description="For focus, that it landed with no raise or message of the shell's behind it: a person reached the "
        "window, the one such sign from a page that reports no input",
    )


class WindowCloseRequest(FrozenModel):
    """The body of ``POST /api/desktops/<id>/windows/<window_id>/close`` (desktop contracts.md section 5.3)."""

    client_id: ClientId | None = Field(
        default=None, description="The client that asked for the close; None from a caller that names none"
    )


ONBOARDING_ACTIVITY_ROUTE: Final[str] = "/api/onboarding-activity"
# What an onboarding report may name beside a member of a fixed set: a tour card's id, a Getting Started tile's key,
# or the template catalog's own id of an entry. Short and lowercase, so no sentence fits through it.
ONBOARDING_IDENTIFIER_PATTERN: Final[str] = r"^[a-z0-9][a-z0-9_-]{0,63}$"
OnboardingIdentifier = Annotated[str, Field(pattern=ONBOARDING_IDENTIFIER_PATTERN)]
MAX_TOUR_CARD_COUNT: Final[int] = 100
TourCardIndex = Annotated[int, Field(ge=0, lt=MAX_TOUR_CARD_COUNT)]
TourCardCount = Annotated[int, Field(ge=1, le=MAX_TOUR_CARD_COUNT)]


class TourStartedReport(FrozenModel):
    """The first card of a run of the show-around tour was shown."""

    kind: Literal[OnboardingActivityKind.TOUR_STARTED] = Field(description="What is reported")
    client_id: ClientId = Field(description="The reporting client")
    trigger: TourTrigger = Field(description="What began the run")
    card_id: OnboardingIdentifier = Field(description="The card the run began at")


class TourCardShownReport(FrozenModel):
    """A card of the show-around tour was shown."""

    kind: Literal[OnboardingActivityKind.TOUR_CARD_SHOWN] = Field(description="What is reported")
    client_id: ClientId = Field(description="The reporting client")
    card_id: OnboardingIdentifier = Field(description="The card shown")
    card_index: TourCardIndex = Field(description="The card's position among the tour's cards, from 0")
    card_count: TourCardCount = Field(description="How many cards the tour has")


# CLEANUP: drop ``TourPausedReport``, ``OnboardingActivityKind.TOUR_PAUSED``, ``TourTrigger.RESUME``, the report's
# case in ``ShellState.record_onboarding_activity``, ``ClientActivityLog.append_tour_paused``, ``TourPausedEvent``
# and ``TOUR_PAUSED_EVENT_TYPE`` around late February 2027, with the tour record's resume fields (``tour.py``): the
# page no longer pauses or resumes a tour and reports neither, so they serve only a page of an earlier release that
# is still loaded. Their rows in desktop contracts.md sections 5.1 and 6, and the event's name in
# docs/system/analytics-collection.md, go with them.
class TourPausedReport(FrozenModel):
    """The show-around tour's pause notice was acknowledged."""

    kind: Literal[OnboardingActivityKind.TOUR_PAUSED] = Field(description="What is reported")
    client_id: ClientId = Field(description="The reporting client")
    card_id: OnboardingIdentifier = Field(description="The card that was up when the tour paused")
    resume_card_id: OnboardingIdentifier = Field(description="The card the tour resumes at")


class TourEndedReport(FrozenModel):
    """A run of the show-around tour ended on a person's press."""

    kind: Literal[OnboardingActivityKind.TOUR_ENDED] = Field(description="What is reported")
    client_id: ClientId = Field(description="The reporting client")
    outcome: TourOutcome = Field(description="Done on the last card, or Exit walkthrough")
    card_id: OnboardingIdentifier = Field(description="The last card shown")
    card_index: TourCardIndex = Field(description="That card's position among the tour's cards, from 0")
    card_count: TourCardCount = Field(description="How many cards the tour has")


class ChecklistItemClickedReport(FrozenModel):
    """A page said an entry of the onboarding checklist was clicked (``shell:onboarding-activity``)."""

    kind: Literal[OnboardingActivityKind.CHECKLIST_ITEM_CLICKED] = Field(description="What is reported")
    client_id: ClientId = Field(description="The reporting client")
    app: AppName = Field(description="The app of the window whose page said so")
    item_id: OnboardingItem = Field(description="The entry clicked")
    is_done: bool = Field(description="Whether the entry was done when it was clicked")


class GettingStartedActionReport(FrozenModel):
    """A page said a tile or a catalog entry of Getting Started was used (``shell:onboarding-activity``)."""

    kind: Literal[OnboardingActivityKind.GETTING_STARTED_ACTION] = Field(description="What is reported")
    client_id: ClientId = Field(description="The reporting client")
    app: AppName = Field(description="The app of the window whose page said so")
    action_kind: GettingStartedActionKind = Field(description="Which part of the page was used")
    action_key: OnboardingIdentifier = Field(
        description="The tile's key, or the catalog's own id of the template or app"
    )


OnboardingActivity = (
    TourStartedReport
    | TourCardShownReport
    | TourPausedReport
    | TourEndedReport
    | ChecklistItemClickedReport
    | GettingStartedActionReport
)


class OnboardingActivityReport(RootModel[Annotated[OnboardingActivity, Field(discriminator="kind")]]):
    """The body of ``POST /api/onboarding-activity`` (desktop contracts.md section 5.1): one thing a shell page
    reports of the onboarding surfaces, chosen by its ``kind``. Every string in it is a member of a fixed set or an
    identifier, so nothing a person typed can be written through it."""


class WindowOpenRequest(FrozenModel):
    """The body of ``POST /api/desktops/<id>/windows`` (desktop contracts.md section 5.3)."""

    app: AppName = Field(description="The app to open a page of")
    path: WindowPath = Field(description="The path under the app origin the page is at, query string included")
    client_id: ClientId = Field(description="The requesting client, whose placement is written at once")
    if_present: IfPresent = Field(
        default=IfPresent.FOCUS, description="Focus a window already at the path, or open another"
    )
    minimized: bool = Field(
        default=False, description="Whether a window this open creates is placed minimized for the client"
    )


class PageShowRequest(FrozenModel):
    """The body of ``POST /api/clients/<id>/show`` (desktop contracts.md section 5.3): the ``show`` op's arguments."""

    app: AppName = Field(description="The app whose page to show")
    path: WindowPath = Field(description="The path to put on the client's screen")
    showing: tuple[WindowPath, ...] = Field(
        default=(), description="The app's other paths that count as already showing it"
    )
    repoint: tuple[WindowPage, ...] = Field(
        default=(), description="The pages whose windows the shell may point at the path"
    )


class LaunchTarget(FrozenModel):
    """Where a launch's page goes (post-launch-paths plan section 3.3)."""

    kind: LaunchTargetKind = Field(
        description="A new window, a window already at the path, a named window, or the show op's choice"
    )
    window_id: WindowId | None = Field(
        default=None, description="The window this client points at the page; required for the window kind"
    )
    beside: WindowId | None = Field(
        default=None,
        description="For the show kind, a window of the desktop the shown window is snapped beside (the multiplayer "
        "spec, section 9.2); none lays nothing out",
    )
    sends_window_path: bool = Field(
        default=True,
        description="Whether the named window's page goes to a POST launch path as its ``window_path``; false for a "
        "text that is not about what the window shows",
    )

    @model_validator(mode="after")
    def _check_fields_fit_the_kind(self) -> "LaunchTarget":
        if (self.kind is LaunchTargetKind.WINDOW) != (self.window_id is not None):
            raise InvalidShellValueError("a launch target names a window exactly when its kind is 'window'")
        if self.beside is not None and self.kind is not LaunchTargetKind.SHOW:
            raise InvalidShellValueError(
                "only a launch target of the 'show' kind lays the shown window out beside one"
            )
        if not self.sends_window_path and self.kind is not LaunchTargetKind.WINDOW:
            raise InvalidShellValueError("only a launch target of the 'window' kind has a window path to withhold")
        return self


class LaunchRequest(FrozenModel):
    """The body of ``POST /api/desktops/<id>/launch`` (post-launch-paths plan section 5.3)."""

    app: AppName = Field(description="The app whose launch path runs")
    launch: LaunchPathId = Field(description="The launch path's id (the synthesized ``open`` included)")
    params: dict[str, str] = Field(default_factory=dict, description="The caller's values for the declared params")
    client_id: ClientId = Field(description="The requesting client, whose placement or page follows the launch")
    target: LaunchTarget = Field(description="Where the page the launch answers goes")
    minimized: bool = Field(
        default=False, description="Whether a window this launch opens is placed minimized for the client"
    )


class LaunchOutcome(FrozenModel):
    """What a launch came to: the window showing the page, the page's path, and whether the window was opened."""

    window: Window = Field(description="The window opened, focused, or navigated, as the requesting client sees it")
    path: WindowPath = Field(description="The page path the launch resolved to")
    is_new: bool = Field(description="True when a window was opened for the page")
    unsaved: RefusalKind | None = Field(
        default=None,
        description="Why the shell could not record where the window is (out_of_space or not_saved); None when it did",
    )


class WindowLocationReport(FrozenModel):
    """The body of ``POST /api/desktops/<id>/windows/<window_id>/location``."""

    client_id: ClientId = Field(
        description="The client whose page reported, whose own path an independent window keeps"
    )
    path: WindowPath = Field(description="Where the page is now")
    title: WindowTitle = Field(description="What the page calls itself now")


class ClientDesktopView(FrozenModel):
    """One desktop as one client sees it: the desktop, the client's layout of it, and its windows at the paths the
    client sees (an independent window at the client's own path)."""

    desktop: Desktop = Field(description="The shared record")
    layout: DesktopLayout = Field(description="The client's layout of the desktop, pinned windows placed")
    seen_windows: tuple[Window, ...] = Field(description="The desktop's windows as the client sees them")


class ShownWindow(FrozenModel):
    """What showing a path came to for one client (the ``show`` op's rule applied): the desktop the window is on,
    the window, how it was put on screen, and whether that was a raise of a pulled-out window's own desktop window."""

    desktop: Desktop = Field(description="The desktop the shown window is on, as it stands after the show")
    window_id: WindowId = Field(description="The window showing the path")
    outcome: ShowOutcome = Field(description="Raised, navigated, the pinned window navigated, or opened")
    is_raised_in_own_window: bool = Field(
        description="The window was pulled out into a desktop window of the embedder's own, so that was raised and "
        "nothing on the desktop moved"
    )
    raised_at: WindowPath | None = Field(
        description="For a raise, the path the raised window was at as the client sees it (the shown path or one of "
        "``showing``); None otherwise"
    )


class ShowChoice(FrozenModel):
    """What a ``show`` op settled on: how it shows the path, on which desktop, and the window (none for an open)."""

    outcome: ShowOutcome = Field(description="Raised, navigated, pinned, or opened")
    desktop_id: DesktopId = Field(description="The desktop the path is shown on")
    window: Window | None = Field(
        description="The window raised or navigated, as the client sees it; None to open one"
    )

    @model_validator(mode="after")
    def _check_a_window_exactly_unless_opening(self) -> "ShowChoice":
        if (self.window is None) != (self.outcome is ShowOutcome.OPENED):
            raise InvalidShellValueError(f"a show names a window unless it opens one, not {self.outcome.value}")
        return self


class WindowOpenOutcome(FrozenModel):
    """What an open came to: the window answered, and whether it was opened rather than found."""

    window: Window = Field(description="The window opened or focused")
    is_new: bool = Field(description="True for an open, False when an existing window was answered")


class DesktopChangeOutcome(FrozenModel):
    """What a desktop write that may change nothing came to: the desktop, and whether it was written."""

    desktop: Desktop = Field(description="The desktop after the edit")
    is_written: bool = Field(description="Whether the edit changed the desktop and was written")


class DesktopsChangeOutcome(FrozenModel):
    """What an edit over every desktop that may change nothing came to: the desktops, and whether they were written."""

    desktops: tuple[Desktop, ...] = Field(description="Every desktop after the edit, in display order")
    is_written: bool = Field(description="Whether the edit changed a desktop and the file was written")


class PlacementsEditOutcome(FrozenModel):
    """What editing a client's layout of a desktop under the state lock came to."""

    layout: DesktopLayout = Field(description="The layout after the edit, stamped when it was written")
    is_written: bool = Field(description="Whether the edit changed the layout and was written")


class ClientArrivalOutcome(FrozenModel):
    """What a client's arrival came to: the desktop it lands on, and the desktop made for its user when one was."""

    desktop_id: DesktopId = Field(description="Where the client lands")
    created_desktop: Desktop | None = Field(description="The desktop seeded for a first-time user, else None")
    replaced_desktop_name: str | None = Field(
        description="The name of the user's earlier desktop when it had been deleted and a fresh one was seeded"
    )


class BrowserArrivalOutcome(FrozenModel):
    """What a browser's arrival came to: the client it is for the requester, and where that client lands."""

    client_id: ClientId = Field(description="The client the browser is for the requester")
    landing: ClientArrivalOutcome | None = Field(
        description="Where the client lands; None while the workspace has no desktop"
    )


class DesktopDeleteOutcome(FrozenModel):
    """What deleting a desktop came to: the desktop that went, and where its clients fall back to."""

    deleted: Desktop = Field(description="The desktop as it was")
    fallback_desktop_id: DesktopId = Field(description="The first remaining desktop")


@pure
def window_view(window: Window, client_paths: Mapping[ClientId, WindowPath]) -> WindowView:
    """The ``window`` object of desktop contracts.md section 5.2: the record, with each client's own path."""
    return WindowView.model_validate({**dict(window), "client_paths": dict(client_paths)})


@pure
def desktop_view(
    desktop: Desktop, client_paths: Mapping[WindowId, Mapping[ClientId, WindowPath]], theme: ThemeId | None
) -> DesktopView:
    """The ``desktop`` object of desktop contracts.md section 5.2: the record of section 4.1 with each window
    carrying ``client_paths``, the path each client's page of an independent window is at (empty for a linked
    window, and for a client at the home path), so a reader of the shell's windows sees what every client shows; and
    ``theme``, the desktop's own theme, or None when it wears the workspace's default."""
    windows = tuple(window_view(window, client_paths.get(window.id, {})) for window in desktop.windows)
    return DesktopView.model_validate(
        {**dict(desktop), "windows": windows, "theme": None if theme is None else str(theme)}
    )


@pure
def shortcut_views(
    shortcuts: Sequence[DesktopShortcut], names_by_target: Mapping[ShortcutTarget, ShortcutNames]
) -> tuple[ShortcutView, ...]:
    """A person's shortcuts as an answer or a push carries them (desktop contracts.md section 5.2): each record with
    what its app and launch path were called (``names_by_target``), None for one never recorded."""
    return tuple(_shortcut_view(shortcut, names_by_target.get(shortcut.target)) for shortcut in shortcuts)


@pure
def _shortcut_view(shortcut: DesktopShortcut, names: ShortcutNames | None) -> ShortcutView:
    return ShortcutView(
        target=shortcut.target,
        mode=shortcut.mode,
        cell=shortcut.cell,
        app_display_name=None if names is None else names.app_display_name,
        launch_label=None if names is None else names.launch_label,
    )


@pure
def desktop_layout_view(layout: DesktopLayout, window_paths: Mapping[WindowId, StoredWindowPath]) -> DesktopLayoutView:
    """The ``layout`` object of desktop contracts.md section 4.2, with the client's stored paths for the desktop's
    independent windows (pinned-taskbar-entries plan section 5.3)."""
    return DesktopLayoutView.model_validate({**dict(layout), "window_paths": dict(window_paths)})


@pure
def effective_window(window: Window, stored: StoredWindowPath | None) -> Window:
    """The window as one client sees it: an independent window wears the client's stored path and title (the home
    path with no title when it has none); a linked window is the shared record."""
    if window.scope is LocationScope.LINKED or stored is None:
        return window
    return window.model_copy_update(
        to_update(window.field_ref().path, stored.path), to_update(window.field_ref().title, stored.title)
    )
