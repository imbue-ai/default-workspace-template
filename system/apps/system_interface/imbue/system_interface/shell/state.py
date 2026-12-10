"""``ShellState``: everything the shell's routes and WebSocket loop share, built in ``main.py`` (or by a test)."""

import os
import threading
from collections import Counter
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final
from typing import assert_never

from app_manifest.manifest import LaunchPathMethod
from app_manifest.manifest import LocationScope
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.registry import RegistryLaunchPath
from app_manifest.registry import RegistryRow
from loguru import logger
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import field_validator
from watchdog.observers.api import BaseObserver
from workspace_layout.desktop_import import CarriedArrangement
from workspace_layout.desktop_import import DesktopImportAnswer
from workspace_layout.desktop_import import DesktopImportBody
from workspace_layout.desktop_import import UninstalledTheme
from workspace_layout.desktop_import import arrangement_participant_of_identity
from workspace_layout.ops import OpRequester
from workspace_layout.ops import requester_spelling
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
from workspace_layout.records import DesktopView
from workspace_layout.records import EntryPresentation
from workspace_layout.records import StoredWindowPath
from workspace_layout.records import Viewport
from workspace_layout.records import Window
from workspace_layout.records import WindowView
from workspace_profile.snapshot import SNAPSHOT_RELATIVE_PATH
from workspace_themes.catalog import CachingThemeCatalogLoader
from workspace_themes.contract import WORKSPACE_COLOR_STATE_PATH
from workspace_themes.data_types import ThemeCatalog
from workspace_themes.interfaces import ThemeCatalogLoaderInterface
from workspace_themes.primitives import ThemeId

from imbue.app_sdk.identity import RequestIdentity
from imbue.app_sdk.identity import participant_key_of
from imbue.app_sdk.identity import visiting_user_id
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from imbue.system_interface.avatar.catalog import AvatarCatalogStore
from imbue.system_interface.avatar.catalog import DEFAULT_AVATAR_CATALOG_DIRECTORY
from imbue.system_interface.avatar.selection import AvatarSelectionStore
from imbue.system_interface.avatar.status import AvatarStatusReader
from imbue.system_interface.avatar.status import agent_events_path_from_environment
from imbue.system_interface.avatar.status import background_tasks_root_from_environment
from imbue.system_interface.file_watch import start_file_watch
from imbue.system_interface.file_watch import stop_file_watch
from imbue.system_interface.profiles import DEFAULT_SHARE_ENV_PATH
from imbue.system_interface.profiles import ProfileResolver
from imbue.system_interface.profiles import UserProfile
from imbue.system_interface.shell.app_lifecycle import AppLifecycleManager
from imbue.system_interface.shell.app_lifecycle import IDLE_SWEEP_INTERVAL_SECONDS
from imbue.system_interface.shell.app_lifecycle import NO_WINDOWS_GRACE_SECONDS
from imbue.system_interface.shell.app_lifecycle import build_app_lifecycle_manager
from imbue.system_interface.shell.app_theming import AppThemingStore
from imbue.system_interface.shell.carried_arrangements import CarriedArrangementStore
from imbue.system_interface.shell.carried_arrangements import arrangement_by_first_known_client
from imbue.system_interface.shell.carried_arrangements import arrangement_within_desktops
from imbue.system_interface.shell.client_activity import ClientActivityLog
from imbue.system_interface.shell.clients import CLIENT_RETENTION
from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.clients import client_id_of_browser
from imbue.system_interface.shell.clients import client_id_of_participant
from imbue.system_interface.shell.clients import entries_wire_json
from imbue.system_interface.shell.close_hints import WindowClosedHintPost
from imbue.system_interface.shell.close_hints import post_window_closed_hint
from imbue.system_interface.shell.close_hints import window_closed_hint
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.data_types import BrowserArrivalOutcome
from imbue.system_interface.shell.data_types import ClientArrivalOutcome
from imbue.system_interface.shell.data_types import ClientDesktopView
from imbue.system_interface.shell.data_types import ClientReportOutcome
from imbue.system_interface.shell.data_types import ClientStateReport
from imbue.system_interface.shell.data_types import DesktopDeleteOutcome
from imbue.system_interface.shell.data_types import LaunchOutcome
from imbue.system_interface.shell.data_types import LaunchRequest
from imbue.system_interface.shell.data_types import PlacementsEditOutcome
from imbue.system_interface.shell.data_types import PlacementsSaveRequest
from imbue.system_interface.shell.data_types import ShownWindow
from imbue.system_interface.shell.data_types import ThemeChoices
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.data_types import WindowInputReport
from imbue.system_interface.shell.data_types import WindowOpenOutcome
from imbue.system_interface.shell.data_types import WindowOpenRequest
from imbue.system_interface.shell.data_types import desktop_view
from imbue.system_interface.shell.data_types import effective_launch_paths
from imbue.system_interface.shell.data_types import effective_window
from imbue.system_interface.shell.data_types import stoppable_program_of
from imbue.system_interface.shell.data_types import window_view
from imbue.system_interface.shell.desktop_document import BackdropSize
from imbue.system_interface.shell.desktop_document import choose_show_target
from imbue.system_interface.shell.desktop_document import default_shortcut_targets_on
from imbue.system_interface.shell.desktop_document import desktop_seeded_from
from imbue.system_interface.shell.desktop_document import find_window
from imbue.system_interface.shell.desktop_document import find_window_at
from imbue.system_interface.shell.desktop_document import pinned_apps
from imbue.system_interface.shell.desktop_document import pinned_window
from imbue.system_interface.shell.desktop_document import placement_of
from imbue.system_interface.shell.desktop_document import require_window
from imbue.system_interface.shell.desktop_document import seed_desktop_shortcuts
from imbue.system_interface.shell.desktop_document import with_pinned_windows_placed
from imbue.system_interface.shell.desktop_document import with_window_placed_on_open
from imbue.system_interface.shell.desktop_document import with_window_raised
from imbue.system_interface.shell.desktop_document import with_windows_side_by_side
from imbue.system_interface.shell.desktop_import_checks import desktop_import_problems
from imbue.system_interface.shell.desktops import DESKTOP_GLYPH_COLORS
from imbue.system_interface.shell.desktops import DesktopStore
from imbue.system_interface.shell.desktops import desktop_kept_by_returning_client
from imbue.system_interface.shell.desktops import desktop_name_for_user
from imbue.system_interface.shell.desktops import next_glyph_index
from imbue.system_interface.shell.desktops import resolve_active_desktop
from imbue.system_interface.shell.desktops import slugify_desktop_name
from imbue.system_interface.shell.desktops import validated_desktop_glyph
from imbue.system_interface.shell.errors import DesktopNotFoundError
from imbue.system_interface.shell.errors import DesktopValueError
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.errors import LaunchUnavailableError
from imbue.system_interface.shell.errors import PinnedWindowError
from imbue.system_interface.shell.errors import ShellStateError
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.inventory import AppInventory
from imbue.system_interface.shell.inventory import DEFAULT_SHARE_DOMAIN_PATH
from imbue.system_interface.shell.launches import LaunchPoster
from imbue.system_interface.shell.launches import post_launch
from imbue.system_interface.shell.launches import resolve_launch_destination
from imbue.system_interface.shell.ownership import desktop_owner_of
from imbue.system_interface.shell.ownership import is_desktop_owned_by
from imbue.system_interface.shell.ownership import visitor_desktop_owners
from imbue.system_interface.shell.placements import PlacementStore
from imbue.system_interface.shell.placements import StoredDesktopLayout
from imbue.system_interface.shell.primitives import BrowserId
from imbue.system_interface.shell.primitives import LaunchTargetKind
from imbue.system_interface.shell.primitives import WindowInputKind
from imbue.system_interface.shell.primitives import mint_save_id
from imbue.system_interface.shell.primitives import mint_window_id
from imbue.system_interface.shell.resource_gauge import AGENT_NOTICE_FILENAME
from imbue.system_interface.shell.resource_gauge import DeliveryStore
from imbue.system_interface.shell.resource_gauge import ResourceGaugeMonitor
from imbue.system_interface.shell.resource_gauge import ResourceGaugeSettingsStore
from imbue.system_interface.shell.resource_gauge import ResourceNotifierInterface
from imbue.system_interface.shell.resource_gauge import read_resource_readings
from imbue.system_interface.shell.resource_gauge import read_shed_ledger_stops
from imbue.system_interface.shell.share_grants import AgentGrantsReader
from imbue.system_interface.shell.share_grants import DEFAULT_AGENT_GRANTS_PATH
from imbue.system_interface.shell.share_grants import DEFAULT_SHARE_GRANTS_PATH
from imbue.system_interface.shell.share_grants import DEFAULT_SHARE_IDENTITIES_PATH
from imbue.system_interface.shell.share_grants import ShareGrantsReader
from imbue.system_interface.shell.share_grants import ShareIdentitiesReader
from imbue.system_interface.shell.state_files import STATE_FILES_LOCK
from imbue.system_interface.shell.theme_watch import ThemeCatalogWatch
from imbue.system_interface.shell.theme_wire import theme_catalog_wire_json
from imbue.system_interface.shell.tour import TourStore
from imbue.system_interface.shell.tray_feed import ChatsActivityStore
from imbue.system_interface.shell.update_notice import UpdateNoticeWatch
from imbue.system_interface.shell.users import UserStore
from imbue.system_interface.shell.wallpapers import DEFAULT_WALLPAPER_FILES_DIRECTORY
from imbue.system_interface.shell.window_paths import WindowPathStore
from imbue.system_interface.shell.workspace_color import WorkspaceColorKeeper
from imbue.system_interface.shell.workspace_color import host_directory_of
from imbue.system_interface.shell.workspace_color import read_agent_records
from imbue.system_interface.update_staleness import WORKSPACE_ROOT_DIRECTORY
from imbue.system_interface.ws_broadcaster import WebSocketBroadcaster

CLIENT_ACTIVITY_EVENTS_PATH: Final[str] = "events/client_activity/events.jsonl"
# How often the client prune of desktop contracts.md section 4.3 re-runs after the one at start.
CLIENT_PRUNE_INTERVAL_SECONDS: Final[float] = 24 * 60 * 60.0


class ShellState(MutableModel):
    """The shell's collaborators: the inventory, the desktop stores, the activity log, the update notice, and the
    broadcaster."""

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid", "frozen": False}

    state_directory: Path = Field(
        frozen=True, description="Where the state files live (desktop contracts.md section 4)"
    )
    inventory: AppInventory = Field(frozen=True, description="The registry and each app's liveness")
    lifecycle: AppLifecycleManager = Field(
        frozen=True, description="Parks, wakes, starts, and stops the stoppable apps (the stop-when-no-windows spec)"
    )
    desktops: DesktopStore = Field(frozen=True, description="desktops.json and default_shortcuts_offered.json")
    app_theming: AppThemingStore = Field(
        frozen=True, description="app_theming.json: the themeable apps whose theming the user turned off"
    )
    placements: PlacementStore = Field(frozen=True, description="The per-client layouts of each desktop")
    window_paths: WindowPathStore = Field(
        frozen=True, description="The per-client paths and titles of independent windows"
    )
    wallpaper_files_directory: Path = Field(
        frozen=True, description="Where the workspace's own wallpaper files are read from, as an absolute path"
    )
    clients: ClientStore = Field(frozen=True, description="clients.json")
    users: UserStore = Field(frozen=True, description="users.json: the desktop made for each signed-in visitor")
    carried_arrangements: CarriedArrangementStore = Field(
        frozen=True, description="carried_arrangements.json: each person's arrangement an import brought in"
    )
    profiles: ProfileResolver = Field(
        frozen=True, description="Each account's display name and avatar, from imbue_cloud through the on-disk cache"
    )
    activity: ClientActivityLog = Field(frozen=True, description="The client-activity event log")
    share_grants: ShareGrantsReader = Field(frozen=True, description="The people's grants the desktop writes")
    share_identities: ShareIdentitiesReader = Field(
        frozen=True, description="What the desktop knew of each granted account, written beside the grants"
    )
    agent_grants: AgentGrantsReader = Field(frozen=True, description="The visiting agents' grants the gateway writes")
    broadcaster: WebSocketBroadcaster = Field(frozen=True, description="The WebSocket fan-out to the shell's windows")
    avatar_catalog: AvatarCatalogStore = Field(
        frozen=True, description="The avatar designs registered in the workspace"
    )
    avatar_selection: AvatarSelectionStore = Field(frozen=True, description="avatar_selection.json")
    tour: TourStore = Field(frozen=True, description="tour.json: whether the show-around tour has run")
    resource_gauge: ResourceGaugeMonitor = Field(
        frozen=True, description="The tray's resource gauge: its readings, its settings, and the warnings it raises"
    )
    avatar_status: AvatarStatusReader = Field(
        frozen=True, description="The avatar's mood, read from mngr's event file"
    )
    update_notice: UpdateNoticeWatch = Field(
        frozen=True, description="The kept rollback point of the last careful-flow apply, watched for the windows"
    )
    themes: ThemeCatalogLoaderInterface = Field(
        frozen=True, description="The workspace's themes (docs/system/blueprint/workspace-themes/)"
    )
    repo_root: Path = Field(frozen=True, description="The workspace's repo root, whose theme folders are watched")
    chats_activity: ChatsActivityStore = Field(
        default_factory=ChatsActivityStore,
        frozen=True,
        description="What every chat is doing, as the chat app last reported it, for the tray's agent card",
    )
    client_prune_interval_seconds: float = Field(
        default=CLIENT_PRUNE_INTERVAL_SECONDS, frozen=True, description="How often stale clients are pruned"
    )
    close_hint_poster: Callable[[WindowClosedHintPost], None] = Field(
        default=post_window_closed_hint,
        frozen=True,
        description="How an app is told a window of its closed; a test records the hints instead",
    )
    launch_poster: LaunchPoster = Field(
        default=post_launch,
        frozen=True,
        description="How a POST launch path is asked for its page; a test answers the posts itself",
    )

    _prune_stop: threading.Event = PrivateAttr(default_factory=threading.Event)
    _theme_watch: ThemeCatalogWatch | None = PrivateAttr(default=None)
    _workspace_color: WorkspaceColorKeeper | None = PrivateAttr(default=None)
    _snapshot_watch: BaseObserver | None = PrivateAttr(default=None)
    _prune_thread: threading.Thread | None = PrivateAttr(default=None)

    @field_validator("wallpaper_files_directory")
    @classmethod
    def _validate_wallpaper_files_directory(cls, value: Path) -> Path:
        """Refuse a relative directory, which each reader would resolve against a root of its own."""
        if not value.is_absolute():
            raise InvalidShellValueError(f"The wallpaper files directory must be absolute, not {str(value)!r}")
        return value

    def start(self) -> None:
        """Prune stale clients (now, and daily from here on), then start the inventory (registry watch, liveness),
        the avatar status reader (the event file watch), and the theme watch (the theme folders and app manifests).
        Each visitor's desktop made before desktops carried an owner is given its visitor first."""
        self.adopt_visitor_desktops()
        self.prune_unseen_clients()
        thread = threading.Thread(target=self._run_client_prune, daemon=True, name="shell-client-prune")
        self._prune_thread = thread
        thread.start()
        self.inventory.start()
        self.lifecycle.start()
        self.update_notice.start()
        self.resource_gauge.start()
        self.avatar_status.start()
        theme_watch = ThemeCatalogWatch(
            repo_root=self.repo_root, loader=self.themes, on_catalog_changed=self.broadcast_themes_changed
        )
        theme_watch.start()
        self._theme_watch = theme_watch
        self.workspace_color.refresh_in_background()
        # The profile snapshot's content comes from a client outside the workspace (the Imbue Studio
        # desktop or the hosted web client), so a change announces itself only through this watch: every
        # page then re-fetches its resolved keybindings. The directory is made first so the watch
        # can start before any client has written a snapshot.
        snapshot_path = self.repo_root / SNAPSHOT_RELATIVE_PATH
        try:
            snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning("Could not prepare the profile snapshot directory: {}", e)
        else:
            self._snapshot_watch = start_file_watch(snapshot_path, self.broadcast_keybindings_changed)

    def stop(self) -> None:
        self.update_notice.stop()
        self.resource_gauge.stop()
        self._prune_stop.set()
        if self._prune_thread is not None:
            self._prune_thread.join(timeout=5)
            self._prune_thread = None
        self.lifecycle.stop()
        self.inventory.stop()
        self.avatar_status.stop()
        if self._theme_watch is not None:
            self._theme_watch.stop()
            self._theme_watch = None
        if self._workspace_color is not None:
            self._workspace_color.stop()
        if self._snapshot_watch is not None:
            stop_file_watch(self._snapshot_watch)
            self._snapshot_watch = None

    def adopt_visitor_desktops(self) -> None:
        """Give each desktop ``users.json`` says was made for a visitor, and which carries no owner, that visitor's
        key (the multiplayer spec, section 8.1), on the first start that runs this: a shell older than desktop owners
        seeded visitors' desktops with none, which reads as the workspace owner's."""
        # CLEANUP: remove this, its call in start(), DesktopStore.adopt_visitor_desktops,
        # VISITOR_DESKTOPS_ADOPTED_FILENAME, ownership's visitor_desktop_owners and with_visitor_owners, and their tests
        # once no workspace can still update from a template older than minds-v0.10.0, whose visitor desktops carry no
        # owner.
        try:
            with STATE_FILES_LOCK:
                outcome = self.desktops.adopt_visitor_desktops(visitor_desktop_owners(self.users.list_users()))
        except ShellStateError as e:
            logger.opt(exception=e).error(
                "Failed to give the visitors' old desktops their visitors; the next start retries"
            )
            return
        if outcome.is_written:
            logger.info("Gave the visitors' desktops made before desktop owners their visitors")
            self.broadcaster.broadcast_desktops_updated(self.desktop_views(outcome.desktops))

    def prune_unseen_clients(self) -> None:
        """Drop every client unseen for the retention period, together with the layouts it owns (desktop contracts.md
        section 4.3), and the arrangements a desktop import carried once their time has passed."""
        now = datetime.now(timezone.utc)
        if self.carried_arrangements.delete_if_expired(now):
            logger.info("Dropped the arrangements a desktop import carried, past their retention")
        pruned = self.clients.prune_unseen(now)
        for client_id in pruned:
            removed = self.placements.delete_client_layouts(client_id)
            is_paths_file_removed = self.window_paths.delete_client_paths(client_id)
            logger.info(
                "Pruned client {} unseen for {} days ({} layout file(s), window paths file removed: {})",
                client_id,
                CLIENT_RETENTION.days,
                removed,
                is_paths_file_removed,
            )
        if pruned:
            self.broadcaster.broadcast_clients_updated()

    def _run_client_prune(self) -> None:
        while not self._prune_stop.wait(timeout=self.client_prune_interval_seconds):
            # A state file that cannot be written today is logged and retried tomorrow.
            try:
                self.prune_unseen_clients()
            except (OSError, ValueError) as e:
                logger.opt(exception=e).error("The stale-client prune failed; the next run will retry")

    # The desktop model (desktop-interface contracts.md sections 4 to 6)

    def list_desktops(self) -> list[Desktop]:
        """Every desktop, the default one created on the first read after the inventory has read the registry once,
        so its shortcuts are seeded from the apps that are actually registered (desktop plan section 3.2), and every
        desktop reconciled with the registry (``_reconcile_desktops_with``)."""
        if not self.inventory.is_registry_read:
            return self.desktops.list_desktops()
        with STATE_FILES_LOCK:
            rows = self._registry_rows()
            self.desktops.ensure_default(lambda: seed_desktop_shortcuts(rows))
            return list(self._reconcile_desktops_with(rows))

    def reconcile_desktops_with_registry(self) -> None:
        """Reconcile every desktop with the registry as it reads now: what the inventory calls after a read that
        changed the rows. It seeds no default desktop, which only a read of the desktops creates. A state file that
        cannot be written is logged, and the next read of the desktops reconciles again."""
        try:
            with STATE_FILES_LOCK:
                self._reconcile_desktops_with(self._registry_rows())
        except ShellStateError as e:
            logger.opt(exception=e).error("Failed to reconcile the desktops with the changed app registry")

    def _registry_rows(self) -> list[RegistryRow]:
        return [entry.row for entry in self.inventory.entries()]

    def _reconcile_desktops_with(self, rows: Sequence[RegistryRow]) -> tuple[Desktop, ...]:
        """Every desktop holding no shortcut of an unregistered app, each registered app's default shortcuts not yet
        offered (desktop plan section 3.2), and one pinned window per pinned app (pinned-taskbar-entries plan section
        3.2). A reconcile that wrote is announced once, after it, so nothing here recurses into itself. Callers hold
        the state lock and read ``rows`` under it."""
        shortcuts_outcome = self.desktops.reconcile_shortcuts_with(rows)
        pinned_outcome = self.desktops.ensure_pinned_windows(pinned_apps(rows), datetime.now(timezone.utc))
        if shortcuts_outcome.is_written or pinned_outcome.is_written:
            self.broadcaster.broadcast_desktops_updated(self.desktop_views(pinned_outcome.desktops))
        return pinned_outcome.desktops

    def create_desktop(self, name: str, color: str | None, glyph: int | None, identity: RequestIdentity) -> Desktop:
        """Register a desktop born with its seeded shortcuts and one pinned window per pinned app, owned by the
        requester (the multiplayer spec, section 8.1: no owner for the workspace owner's), and tell everyone. With
        no colour or glyph it gets the next free glyph and that glyph's colour, as a visitor's does. The other
        desktops are reconciled with the same rows first, under the same lock, so a default shortcut the new desktop
        is seeded with is offered on every desktop."""
        now = datetime.now(timezone.utc)
        with STATE_FILES_LOCK:
            is_registry_read = self.inventory.is_registry_read
            rows = self._registry_rows() if is_registry_read else []
            desktops = self._reconcile_desktops_with(rows) if is_registry_read else self.desktops.list_desktops()
            chosen_glyph = (
                validated_desktop_glyph(glyph)
                if glyph is not None
                else next_glyph_index([desktop.glyph for desktop in desktops])
            )
            desktop = self.desktops.create_desktop(
                name,
                color if color is not None else DESKTOP_GLYPH_COLORS[chosen_glyph],
                chosen_glyph,
                seed_desktop_shortcuts(rows),
                [pinned_window(app_pin, now) for app_pin in pinned_apps(rows)],
                desktop_owner_of(identity),
                rows,
            )
        self.broadcast_desktops_updated()
        return desktop

    def reorder_desktops(self, ordered_own_ids: Sequence[DesktopId], identity: RequestIdentity) -> list[Desktop]:
        """Put the requester's own desktops in the order given (the multiplayer spec, section 8.2) and tell
        everyone; raises DesktopValueError for an order that is not exactly their own desktops."""
        reordered = self.desktops.reorder_desktops(ordered_own_ids, identity)
        self.broadcast_desktops_updated()
        return reordered

    def import_desktops(self, body: DesktopImportBody) -> DesktopImportAnswer:
        """Replace every desktop with another workspace's (``workspace_layout.desktop_import``): its desktops and
        themes, the visitors its desktops were made for, and each person's arrangement, which exactly one browser of
        theirs takes up: their browser known here that was seen last, now, or with none known, the first of theirs to
        arrive within the client retention period. Raises DesktopValueError, changing nothing, for a body that names
        anything this workspace does not hold."""
        now = datetime.now(timezone.utc)
        carried_until = now + CLIENT_RETENTION
        with STATE_FILES_LOCK:
            if not self.inventory.is_registry_read:
                raise DesktopValueError("The app registry has not been read yet; import once the shell is up")
            rows = self._registry_rows()
            problems = desktop_import_problems(body, rows)
            if problems:
                raise DesktopValueError(f"The desktop import was refused: {'; '.join(problems)}")
            themes, uninstalled_themes = _installed_theme_choices(body, self.themes.load())
            offered = frozenset(body.offered_shortcut_targets) if body.offered_shortcut_targets is not None else None
            replaced = self.desktops.replace_desktops(body.desktops, themes, offered, rows)
            self._record_imported_visitors(body)
            arrangements = tuple(
                arrangement_within_desktops(arrangement, body.desktops) for arrangement in body.arrangements
            )
            desktops = self._reconcile_desktops_with(rows)
            imported_ids = {desktop.id for desktop in desktops}
            for desktop in replaced:
                if desktop.id not in imported_ids:
                    self.placements.delete_desktop_layouts(desktop.id)
            known_clients = self.clients.list_clients()
            arrangement_by_client_id = arrangement_by_first_known_client(known_clients, arrangements)
            taken_up = {arrangement.participant for arrangement in arrangement_by_client_id.values()}
            self.carried_arrangements.replace(
                tuple(arrangement for arrangement in arrangements if arrangement.participant not in taken_up),
                carried_until,
            )
            for record in known_clients:
                self._rearrange_known_client(record, arrangement_by_client_id.get(record.id), desktops, now)
            rearranged_ids = tuple(arrangement_by_client_id)
        self.broadcast_desktops_updated()
        self.broadcast_themes_changed()
        imported_window_ids = {window.id for desktop in desktops for window in desktop.windows}
        for desktop in replaced:
            self._hint_windows_closed(
                desktop.id, [window for window in desktop.windows if window.id not in imported_window_ids]
            )
        self.lifecycle.wake_soon()
        logger.info(
            "Imported {} desktop(s) and {} visitor(s); {} client(s) took up their arrangement",
            len(desktops),
            len(body.visitors),
            len(rearranged_ids),
        )
        return DesktopImportAnswer(
            desktop_ids=tuple(desktop.id for desktop in desktops),
            rearranged_client_ids=rearranged_ids,
            carried_until=carried_until,
            uninstalled_themes=uninstalled_themes,
        )

    def _record_imported_visitors(self, body: DesktopImportBody) -> None:
        """Record each visitor an import brought on the desktop made for them, under that desktop's imported name.
        Runs under the state lock, after the import's desktops are written."""
        name_by_desktop_id = {desktop.id: desktop.name for desktop in body.desktops}
        for visitor in body.visitors:
            self.users.record_user(
                UserRecord(
                    user_id=visitor.user_id,
                    desktop_id=visitor.desktop_id,
                    desktop_name=name_by_desktop_id[visitor.desktop_id],
                    email=visitor.email,
                    display_name=visitor.display_name,
                    last_seen=visitor.last_seen,
                )
            )

    def _rearrange_known_client(
        self,
        record: ClientRecord,
        arrangement: CarriedArrangement | None,
        desktops: Sequence[Desktop],
        now: datetime,
    ) -> None:
        """Give a client known before an import ``arrangement`` in place of every layout and window path it had, and
        move it onto the desktop that person was last on. One without keeps no layout and lands where the rule of
        contracts.md section 4.3 puts it. Runs under the state lock."""
        self.placements.delete_client_layouts(record.id)
        self.window_paths.delete_client_paths(record.id)
        landing = self._take_up_arrangement(record.id, arrangement, desktops, now)
        if landing is None:
            landing = resolve_active_desktop(record, desktops)
        if landing is not None:
            self.set_client_active_desktop(record.id, landing)
        for desktop in desktops:
            self.broadcaster.broadcast_placements_updated(str(desktop.id), str(record.id), mint_save_id())

    def _take_up_arrangement(
        self,
        client_id: ClientId,
        arrangement: CarriedArrangement | None,
        desktops: Sequence[Desktop],
        now: datetime,
    ) -> DesktopId | None:
        """Write a carried arrangement's layouts and window paths as the client's own, and answer the desktop it was
        last on, when it still stands; None for no arrangement. Runs under the state lock."""
        if arrangement is None:
            return None
        desktop_ids = {desktop.id for desktop in desktops}
        for desktop_id, layout in arrangement.layout_by_desktop_id.items():
            if desktop_id in desktop_ids:
                self.placements.write_layout(desktop_id, client_id, layout, now)
        if arrangement.window_path_by_window_id:
            self.window_paths.replace_paths(client_id, arrangement.window_path_by_window_id)
        return arrangement.active_desktop if arrangement.active_desktop in desktop_ids else None

    def require_app_entry(self, app: str) -> AppInventoryEntry:
        """The inventory entry of a registered app; raises DesktopValueError (a 400) for any other name."""
        entry = self.inventory.entry(app)
        if entry is None:
            raise DesktopValueError(f"No registered app named {app!r}")
        return entry

    def is_window_maximizable(self, window: Window) -> bool:
        """Whether the window may be snapped, maximized, or made fullscreen: not when its app declares
        ``can_maximize = false`` (desktop contracts.md section 10). A window whose app is not registered reads as
        the default."""
        entry = self.inventory.entry(str(window.app))
        return entry is None or entry.row.window.can_maximize

    def require_launch_path(self, entry: AppInventoryEntry, launch: LaunchPathId) -> RegistryLaunchPath:
        """The launch path the app offers under ``launch`` (the synthesized ``open`` included); raises
        DesktopValueError (a 400) for any other id."""
        launch_path = next(
            (candidate for candidate in effective_launch_paths(entry.row) if candidate.id == launch), None
        )
        if launch_path is None:
            raise DesktopValueError(f"App {str(entry.row.name)!r} declares no launch path {str(launch)!r}")
        return launch_path

    def launch_destination(
        self,
        entry: AppInventoryEntry,
        launch_path: RegistryLaunchPath,
        params: Mapping[str, str],
        client_id: ClientId | None,
        desktop_id: DesktopId | None,
        window_path: WindowPath | None,
    ) -> WindowPath:
        """The page a launch of the path opens (post-launch-paths plan section 3.2): built for a GET launch path,
        asked of the app for a POST one, with the requesting client, its desktop, and the aimed-at window's path as
        the envelope. A POST to a stoppable app that is stopped wakes it first and waits for it to answer (the
        stop-when-no-windows spec, section 5.6) when the lifecycle manager owns the live workspace's apps; a
        preview's does not, and its post fails as one to any unreachable app does. Raises LaunchRefusedError (a
        400) and LaunchUnavailableError (a 502)."""
        if launch_path.method is LaunchPathMethod.POST and not entry.is_running and self.lifecycle.is_enabled:
            is_stoppable = stoppable_program_of(entry, self.inventory.entries()) is not None
            if is_stoppable and not self.lifecycle.wake_and_wait(entry):
                raise LaunchUnavailableError(f"{entry.row.name} is stopped and could not be brought up for the launch")
        return resolve_launch_destination(
            entry, launch_path, params, client_id, desktop_id, window_path, self.launch_poster
        )

    def _client_desktop_view(self, desktop: Desktop, client_id: ClientId) -> ClientDesktopView:
        """The desktop as one client sees it: its layout, and the windows at the client's own paths."""
        return ClientDesktopView(
            desktop=desktop,
            layout=self.read_desktop_layout(desktop, client_id),
            seen_windows=self.windows_for_client(desktop, client_id),
        )

    def show_window(
        self,
        client_id: ClientId,
        desktop: Desktop,
        app: AppName,
        path: WindowPath,
        showing: AbstractSet[WindowPath],
        repoint: AbstractSet[WindowPage],
        is_every_desktop_searched: bool,
        is_minimized: bool,
        requester: OpRequester | None,
    ) -> ShownWindow:
        """Put ``path`` of ``app`` on the client's screen by the ``show`` op's rule (desktop contracts.md section 8,
        ``choose_show_target``): a window already at the path raised (on the given desktop, or on any desktop when
        ``is_every_desktop_searched``), else a window on a page in ``repoint`` or the app's pinned window navigated
        there, else a new window opened on the desktop (placed minimized for the client when ``is_minimized``, as
        an open is); a pulled-out window is left where it is."""
        self.require_app_entry(str(app))
        others = (
            [self._client_desktop_view(other, client_id) for other in self.list_desktops() if other.id != desktop.id]
            if is_every_desktop_searched
            else []
        )
        choice = choose_show_target(self._client_desktop_view(desktop, client_id), others, app, path, showing, repoint)
        shown_on = self.get_desktop(choice.desktop_id)
        is_raised_in_own_window = False
        raised_at: WindowPath | None = None
        if choice.window is None:
            request = WindowOpenRequest(
                app=app, path=path, client_id=client_id, if_present=IfPresent.NEW, minimized=is_minimized
            )
            window_id = self.open_window(shown_on.id, request, requester).window.id
        else:
            window_id = choice.window.id
            if choice.outcome is ShowOutcome.RAISED:
                raised_at = choice.window.path
            else:
                # As a ``navigate`` does: an independent window moves for this client alone, a linked one for everyone.
                self.report_window_location(shown_on.id, window_id, client_id, path, choice.window.title)
            is_raised_in_own_window = placement_of(
                self.read_desktop_layout(shown_on, client_id), window_id
            ).is_detached
            if not is_raised_in_own_window:
                self.edit_desktop_layout(shown_on, client_id, lambda current: with_window_raised(current, window_id))
        return ShownWindow(
            desktop=self.get_desktop(shown_on.id),
            window_id=window_id,
            outcome=choice.outcome,
            is_raised_in_own_window=is_raised_in_own_window,
            raised_at=raised_at,
        )

    def launch(self, desktop_id: str, request: LaunchRequest) -> LaunchOutcome:
        """Run a launch path for a client (post-launch-paths plan section 5.3): resolve the page it opens, then open a
        window there (the ``new`` and ``focus`` targets, as ``open_window`` does), point the named window at it (the
        ``window`` target, as the op route's ``navigate`` does), or put it on screen by the ``show`` op's rule and,
        when the target names a window, lay the shown window out beside it (the ``show`` target; the multiplayer
        spec, section 9.2)."""
        desktop = self.get_desktop(desktop_id)
        entry = self.require_app_entry(str(request.app))
        launch_path = self.require_launch_path(entry, request.launch)
        match request.target.kind:
            case LaunchTargetKind.NEW | LaunchTargetKind.FOCUS:
                path = self.launch_destination(entry, launch_path, request.params, request.client_id, desktop.id, None)
                if_present = IfPresent.NEW if request.target.kind is LaunchTargetKind.NEW else IfPresent.FOCUS
                opened = self.open_window(
                    desktop.id,
                    WindowOpenRequest(
                        app=request.app,
                        path=path,
                        client_id=request.client_id,
                        if_present=if_present,
                        minimized=request.minimized,
                    ),
                    None,
                )
                return LaunchOutcome(window=opened.window, path=path, is_new=opened.is_new)
            case LaunchTargetKind.WINDOW:
                assert request.target.window_id is not None, "a window target names its window"
                window = require_window(desktop, request.target.window_id)
                if window.app != request.app:
                    raise DesktopValueError(
                        f"Window {str(window.id)} shows {str(window.app)!r}, not {str(request.app)!r}"
                    )
                seen = effective_window(window, self.read_window_paths(desktop, request.client_id).get(window.id))
                window_path = seen.path if request.target.sends_window_path else None
                path = self.launch_destination(
                    entry, launch_path, request.params, request.client_id, desktop.id, window_path
                )
                navigated = self.report_window_location(desktop.id, window.id, request.client_id, path, seen.title)
                return LaunchOutcome(window=navigated, path=path, is_new=False)
            case LaunchTargetKind.SHOW:
                beside = require_window(desktop, request.target.beside) if request.target.beside is not None else None
                path = self.launch_destination(entry, launch_path, request.params, request.client_id, desktop.id, None)
                shown = self.show_window(
                    request.client_id,
                    desktop,
                    request.app,
                    path,
                    showing=set(),
                    repoint=set(),
                    is_every_desktop_searched=False,
                    is_minimized=request.minimized,
                    requester=None,
                )
                window = require_window(shown.desktop, shown.window_id)
                # The pinned window's own balloon names it as ``beside`` and the show navigates it: one window, nothing
                # to lay out beside.
                if beside is not None and beside.id != shown.window_id and not shown.is_raised_in_own_window:
                    layout = self.read_desktop_layout(shown.desktop, request.client_id)
                    # A ``beside`` pulled out into a window of the chrome's own is left out, as the shown window is:
                    # snapping it would pull it back.
                    if not placement_of(layout, beside.id).is_detached:
                        unsnappable_ids = {
                            candidate.id for candidate in (window, beside) if not self.is_window_maximizable(candidate)
                        }
                        self.edit_desktop_layout(
                            shown.desktop,
                            request.client_id,
                            lambda current: with_windows_side_by_side(current, window.id, beside.id, unsnappable_ids),
                        )
                seen = effective_window(
                    window, self.read_window_paths(shown.desktop, request.client_id).get(window.id)
                )
                return LaunchOutcome(window=seen, path=path, is_new=shown.outcome is ShowOutcome.OPENED)
            case _ as unreachable:
                assert_never(unreachable)

    def get_desktop(self, desktop_id: str) -> Desktop:
        for desktop in self.list_desktops():
            if desktop.id == desktop_id:
                return desktop
        raise DesktopNotFoundError(desktop_id)

    def broadcast_desktops_updated(self) -> None:
        self.broadcaster.broadcast_desktops_updated(self.desktop_views(self.list_desktops()))

    @property
    def workspace_color(self) -> WorkspaceColorKeeper:
        """The workspace colour the shell keeps for every app (docs/system/blueprint/design-system-rollout/)."""
        if self._workspace_color is None:
            host_directory = host_directory_of(os.environ)
            self._workspace_color = WorkspaceColorKeeper(
                state_path=self.repo_root / WORKSPACE_COLOR_STATE_PATH,
                on_changed=self.broadcast_themes_changed,
                list_agents=lambda: read_agent_records(host_directory),
            )
        return self._workspace_color

    def broadcast_themes_changed(self) -> None:
        """Send every window the theme catalog, the workspace's default, and the workspace colour, after any
        changed."""
        self.broadcaster.broadcast_themes_changed(
            theme_catalog_wire_json(
                self.themes.load(), self.desktops.read_theme_choices(), self.workspace_color.read()
            )
        )

    def broadcast_keybindings_changed(self) -> None:
        """Tell every window somebody changed a keybinding; each page re-fetches its resolved chords."""
        self.broadcaster.broadcast_keybindings_changed()

    def desktop_views(self, desktops: Sequence[Desktop]) -> list[DesktopView]:
        """The ``desktops`` of a listing or a ``desktops_updated``: every client's stored path for each independent
        window rides on the window, read once for the whole list."""
        by_client = self.window_paths.read_all_paths(self._independent_window_ids())
        by_window: dict[WindowId, dict[ClientId, WindowPath]] = {}
        for client_id, paths in by_client.items():
            for window_id, stored in paths.items():
                by_window.setdefault(window_id, {})[client_id] = stored.path
        theme_by_desktop_id = self.desktops.read_theme_choices().theme_by_desktop_id
        return [desktop_view(desktop, by_window, theme_by_desktop_id.get(desktop.id)) for desktop in desktops]

    def desktop_view(self, desktop: Desktop) -> DesktopView:
        (view,) = self.desktop_views((desktop,))
        return view

    def window_view(self, window: Window) -> WindowView:
        """One window as a listing shows it, with each client's own path when it is independent."""
        by_client = self.window_paths.read_all_paths({window.id})
        return window_view(
            window, {client_id: paths[window.id].path for client_id, paths in by_client.items() if window.id in paths}
        )

    def read_desktop_layout(self, desktop: Desktop, client_id: ClientId) -> DesktopLayout:
        """The client's layout of the desktop as it reads: its own file with stale placements dropped, else empty,
        and every pinned window it has never placed at the pinned frame for its backdrop (pinned-taskbar-entries plan
        section 4.3)."""
        stored = self.placements.read_layout(str(desktop.id), client_id, {window.id for window in desktop.windows})
        return with_pinned_windows_placed(stored, desktop, self._reported_backdrop(client_id))

    def _reported_backdrop(self, client_id: ClientId) -> BackdropSize | None:
        """The backdrop size the client's desktop layout last reported; None before it has."""
        record = self.clients.get_client(client_id)
        if record is None or record.viewport is None:
            return None
        return BackdropSize(width=record.viewport.width, height=record.viewport.height)

    def read_window_paths(self, desktop: Desktop, client_id: ClientId) -> dict[WindowId, StoredWindowPath]:
        """The client's stored paths and titles for the desktop's independent windows, by window id."""
        independent = {window.id for window in desktop.windows if window.scope is LocationScope.INDEPENDENT}
        return self.window_paths.read_paths(client_id, independent)

    def windows_for_client(self, desktop: Desktop, client_id: ClientId) -> tuple[Window, ...]:
        """The desktop's windows as ``client_id`` sees them, in opening order: each independent one at the client's
        own path and title, which is where an op's ``self`` looks for the requester's marker."""
        stored = self.read_window_paths(desktop, client_id)
        return tuple(effective_window(window, stored.get(window.id)) for window in desktop.windows)

    def _broadcast_placements_written(self, rewritten: Sequence[StoredDesktopLayout]) -> None:
        for stored in rewritten:
            self.broadcaster.broadcast_placements_updated(
                str(stored.desktop_id), str(stored.client_id), mint_save_id()
            )

    def _edit_placements(
        self, desktop: Desktop, client_id: ClientId, transform: Callable[[DesktopLayout], DesktopLayout]
    ) -> PlacementsEditOutcome:
        # The edit starts from the layout as the client reads it, pinned windows placed, so an op's first restore of
        # a pinned window lands where a click's would.
        backdrop = self._reported_backdrop(client_id)
        return self.placements.edit_layout(
            desktop.id,
            client_id,
            {window.id for window in desktop.windows},
            lambda current: transform(with_pinned_windows_placed(current, desktop, backdrop)),
            datetime.now(timezone.utc),
        )

    def _announce_placements_edit(self, desktop: Desktop, client_id: ClientId, outcome: PlacementsEditOutcome) -> None:
        if outcome.is_written:
            self._broadcast_placements_written(
                [StoredDesktopLayout(desktop_id=desktop.id, client_id=client_id, layout=outcome.layout)]
            )

    def edit_desktop_layout(
        self, desktop: Desktop, client_id: ClientId, transform: Callable[[DesktopLayout], DesktopLayout]
    ) -> DesktopLayout:
        """Apply the shell's own edit (an open, an agent op) to one client's layout of the desktop, and announce a
        write with a save id the shell minted; an edit that changes nothing writes and announces nothing."""
        outcome = self._edit_placements(desktop, client_id, transform)
        self._announce_placements_edit(desktop, client_id, outcome)
        return outcome.layout

    def save_browser_placements(self, desktop_id: str, request: PlacementsSaveRequest) -> DesktopLayout | None:
        """A browser's save of its layout, announced with the window's own save id; None when it changed nothing.
        Raises StalePlacementsSaveError for a save based on an older layout."""
        desktop = self.get_desktop(desktop_id)
        saved = self.placements.save_browser_layout(
            desktop.id,
            request.client_id,
            request.placements,
            request.base_updated_at,
            {window.id for window in desktop.windows},
            datetime.now(timezone.utc),
        )
        if saved is not None:
            self.broadcaster.broadcast_placements_updated(
                str(desktop.id), str(request.client_id), str(request.save_id)
            )
        return saved

    def open_window(
        self, desktop_id: str, request: WindowOpenRequest, requester: OpRequester | None
    ) -> WindowOpenOutcome:
        """Open a window of ``request.app`` at ``request.path`` on the desktop for everyone, placed at once in the
        requesting client's layout (shown, or minimized when ``request.minimized``); with ``if_present`` focus, a
        window of the app already at that exact path is answered instead, restored and raised there unless the open
        asked for minimized, in which case it is left as placed (desktop plan section 4.1). Every answer is recorded
        in the client-activity log as a ``window_opened``, with ``requester`` (an op's, None for a client's own)."""
        desktop = self.get_desktop(desktop_id)
        self.require_app_entry(str(request.app))
        is_minimized = request.minimized
        if request.if_present is IfPresent.FOCUS:
            existing = find_window_at(desktop, request.app, request.path)
            if existing is not None:
                if not is_minimized:
                    self.edit_desktop_layout(
                        desktop, request.client_id, lambda layout: with_window_raised(layout, existing.id)
                    )
                self._record_window_opened(request.client_id, desktop.id, existing, is_new=False, requester=requester)
                return WindowOpenOutcome(window=existing, is_new=False)
        opened_on, window = self._append_window(desktop, request.app, request.path)
        placed = self._edit_placements(
            opened_on,
            request.client_id,
            lambda layout: with_window_placed_on_open(layout, window.id, is_minimized),
        )
        # The window is announced before the placement that arranges it, so no client reads the placement as one of
        # a window its desktop does not hold.
        self.broadcast_desktops_updated()
        self._announce_placements_edit(opened_on, request.client_id, placed)
        logger.info("Opened window {} of {} at {} on desktop {}", window.id, window.app, window.path, desktop.id)
        self._record_window_opened(request.client_id, desktop.id, window, is_new=True, requester=requester)
        self.lifecycle.wake_soon()
        return WindowOpenOutcome(window=window, is_new=True)

    def open_window_unplaced(
        self, desktop_id: str, app: AppName, path: WindowPath, if_present: IfPresent, requester: OpRequester | None
    ) -> WindowOpenOutcome:
        """An open with no client to place it for (an agent's, with nobody connected): the window exists on the
        desktop for everyone and reads as minimized in every layout; with ``if_present`` focus, a window of the app
        already at the path is answered as it stands. Recorded as a ``window_opened`` with no client."""
        desktop = self.get_desktop(desktop_id)
        self.require_app_entry(str(app))
        if if_present is IfPresent.FOCUS:
            existing = find_window_at(desktop, app, path)
            if existing is not None:
                self._record_window_opened("", desktop.id, existing, is_new=False, requester=requester)
                return WindowOpenOutcome(window=existing, is_new=False)
        _, window = self._append_window(desktop, app, path)
        self.broadcast_desktops_updated()
        logger.info("Opened window {} of {} at {} on desktop {} for no client", window.id, app, path, desktop.id)
        self._record_window_opened("", desktop.id, window, is_new=True, requester=requester)
        self.lifecycle.wake_soon()
        return WindowOpenOutcome(window=window, is_new=True)

    def _record_window_opened(
        self, client_id: str, desktop_id: str, window: Window, is_new: bool, requester: OpRequester | None
    ) -> None:
        """Append the open to the client-activity log; a failed append is logged and never fails the open."""
        try:
            self.activity.append_window_opened(
                client_id=client_id,
                desktop_id=desktop_id,
                app=str(window.app),
                window_id=str(window.id),
                is_new=is_new,
                requester=requester_spelling(requester),
            )
        except OSError as e:
            logger.opt(exception=e).warning("Failed to record the open of window {} of {}", window.id, window.app)

    def record_window_input(self, client_id: ClientId, reports: Sequence[WindowInputReport]) -> None:
        """Record a heartbeat's input reports in the client-activity log as ``window_input`` events (the
        app-usage-signals spec, section 6.2). A window still on a desktop is recorded with that desktop's app and
        desktop, whatever the page said; one that is gone with the reported app, which must be registered, and the
        client's active desktop. Input reports go first, so a window reported with both kinds in one heartbeat is
        written as input. A heartbeat reporting no window reads nothing, and a desktops record the shell cannot bring
        up to date drops the reports with a warning, never the heartbeat."""
        if not reports:
            return
        now = datetime.now(timezone.utc)
        try:
            desktops = self.list_desktops()
        except ShellStateError as e:
            logger.opt(exception=e).warning(
                "Dropped {} input reports of client {}: the desktops cannot be read", len(reports), client_id
            )
            return
        window_by_id = {window.id: (desktop, window) for desktop in desktops for window in desktop.windows}
        active_desktop_id = ""
        if any(report.window_id not in window_by_id for report in reports):
            active_desktop = resolve_active_desktop(self.clients.get_client(str(client_id)), desktops)
            active_desktop_id = "" if active_desktop is None else str(active_desktop)
        for report in sorted(reports, key=lambda report: report.kind is not WindowInputKind.INPUT):
            found = window_by_id.get(report.window_id)
            if found is not None:
                desktop, window = found
                desktop_id, app = str(desktop.id), str(window.app)
            elif self.inventory.entry(str(report.app)) is None:
                logger.warning(
                    "Dropped an input report for window {} of unregistered app {!r}", report.window_id, report.app
                )
                continue
            else:
                desktop_id, app = active_desktop_id, str(report.app)
            try:
                self.activity.append_window_input(
                    client_id=str(client_id),
                    desktop_id=desktop_id,
                    app=app,
                    window_id=str(report.window_id),
                    kind=report.kind,
                    now=now,
                )
            except OSError as e:
                logger.opt(exception=e).warning("Failed to record input in window {} of {}", report.window_id, app)

    def _append_window(self, desktop: Desktop, app: AppName, path: WindowPath) -> tuple[Desktop, Window]:
        """Mint a window and write it onto the desktop."""
        window = Window(
            id=mint_window_id(),
            app=app,
            path=path,
            title=WindowTitle(""),
            opened_at=datetime.now(timezone.utc),
        )
        return self.desktops.open_window(desktop.id, window), window

    def quit_app(self, app: str) -> None:
        """Quit an app (the stop-when-no-windows spec, section 7): close every window of it on every desktop through
        the ordinary close (a pinned window, never closed, stays), then stop its program at once. Raises what the
        lifecycle manager's stop raises."""
        for desktop in self.list_desktops():
            for window in desktop.windows:
                if window.app == app and not window.is_pinned:
                    self.close_window(desktop.id, window.id)
        self.lifecycle.stop_app(app)

    def close_window(self, desktop_id: str, window_id: WindowId) -> bool:
        """Close a window for everyone: off the desktop and out of every client's layout of it, and its app told;
        False when the desktop did not hold it (idempotent). Raises PinnedWindowError (a 409) for a pinned window,
        which is never closed."""
        desktop = self.get_desktop(desktop_id)
        closing = find_window(desktop, window_id)
        if closing is None:
            return False
        if closing.is_pinned:
            raise PinnedWindowError(f"Window {window_id} is pinned and cannot be closed; minimize it instead")
        outcome = self.desktops.close_window(desktop_id, window_id)
        if not outcome.is_written:
            return False
        rewritten = self.placements.drop_window_everywhere(desktop_id, window_id, datetime.now(timezone.utc))
        self.clients.drop_windows((window_id,))
        self.broadcast_desktops_updated()
        self._broadcast_placements_written(rewritten)
        logger.info("Closed window {} on desktop {} ({} layout(s) rewritten)", window_id, desktop_id, len(rewritten))
        self._hint_windows_closed(desktop.id, (closing,))
        self.lifecycle.wake_soon()
        return True

    def _hint_windows_closed(self, desktop_id: DesktopId, windows: Sequence[Window]) -> None:
        """Tell each closed window's app, when its row names a window_closed_path (window-bound-resources spec
        section 4.6) and the app is running: a stopped app's port is the shell's parker, which would wake the app
        to tell it a window closed (the stop-when-no-windows spec, decision 9)."""
        for window in windows:
            entry = self.inventory.entry(str(window.app))
            if entry is None or not entry.is_running:
                continue
            hint = window_closed_hint(entry, desktop_id, window)
            if hint is not None:
                self.close_hint_poster(hint)

    def report_window_location(
        self, desktop_id: str, window_id: WindowId, client_id: ClientId, path: WindowPath, title: WindowTitle
    ) -> Window:
        """Store what a page reported for its window and tell whoever follows it: a linked window's record for
        everyone, an independent window's path for the reporting client alone (its other windows refetch the
        layout, announced with a save id the shell minted). Answers the window as the client sees it; a report that
        changes nothing is silent."""
        desktop = self.get_desktop(desktop_id)
        window = require_window(desktop, window_id)
        if window.scope is LocationScope.LINKED:
            outcome = self.desktops.set_window_location(desktop_id, window_id, path, title)
            if outcome.is_written:
                self.broadcast_desktops_updated()
            return next(candidate for candidate in outcome.desktop.windows if candidate.id == window_id)
        stored = StoredWindowPath(path=path, title=title)
        if self.window_paths.set_path(client_id, window_id, stored, self._independent_window_ids):
            self.broadcaster.broadcast_placements_updated(str(desktop.id), str(client_id), mint_save_id())
        return effective_window(window, stored)

    def _independent_window_ids(self) -> set[WindowId]:
        """The independent windows of every desktop: the entries a client's window-paths file may still name."""
        return {
            window.id
            for desktop in self.desktops.list_desktops()
            for window in desktop.windows
            if window.scope is LocationScope.INDEPENDENT
        }

    def delete_desktop(self, desktop_id: str) -> DesktopDeleteOutcome:
        """Delete a desktop with its windows and every client's layout of it, and move the clients on it to the
        first remaining desktop. Raises LastDesktopError for the last one."""
        outcome = self.desktops.delete_desktop(desktop_id)
        self.placements.delete_desktop_layouts(desktop_id)
        self.clients.drop_windows([window.id for window in outcome.deleted.windows])
        for client in self.clients.list_clients():
            if client.active_desktop == outcome.deleted.id:
                self.set_client_active_desktop(client.id, outcome.fallback_desktop_id)
        self.broadcast_desktops_updated()
        logger.info("Deleted desktop {} (fallback {})", desktop_id, outcome.fallback_desktop_id)
        self._hint_windows_closed(outcome.deleted.id, outcome.deleted.windows)
        self.lifecycle.wake_soon()
        return outcome

    def set_client_active_desktop(self, client_id: ClientId, desktop_id: DesktopId) -> bool:
        """Move a client onto a desktop and tell its windows; answers whether the stored desktop actually moved."""
        outcome = self.clients.set_active_desktop(client_id, desktop_id, datetime.now(timezone.utc))
        if outcome.is_active_desktop_changed:
            self.broadcaster.broadcast_active_desktop_changed(
                str(client_id), str(desktop_id), outcome.record.desktop_revision, None
            )
        return outcome.is_active_desktop_changed

    def arrive_browser(self, browser_id: BrowserId, identity: RequestIdentity) -> BrowserArrivalOutcome:
        """A shell page has loaded in a browser: the client that browser is for the requester arrives."""
        self._rehome_visitor_client_of(browser_id)
        client_id = client_id_of_browser(browser_id, identity)
        return BrowserArrivalOutcome(client_id=client_id, landing=self.arrive_client(client_id, identity))

    def _rehome_visitor_client_of(self, browser_id: BrowserId) -> None:
        """Move a visitor's client recorded under the browser's own id, with its layouts, to that visitor's client of
        the browser. A shell older than per-person clients kept one record per browser, whoever arrived in it."""
        # CLEANUP: remove this, its call in arrive_browser, ClientStore.move_client,
        # PlacementStore.move_client_layouts, WindowPathStore.move_client_paths, and their tests once CLIENT_RETENTION
        # has passed since every workspace updated to a template with per-person clients: by then each such record
        # has been moved here or pruned.
        shared_id = ClientId(str(browser_id))
        with STATE_FILES_LOCK:
            record = self.clients.get_client(shared_id)
            if record is None or record.user_id is None:
                return
            own_id = client_id_of_participant(browser_id, ParticipantKey(f"user:{record.user_id}"))
            is_moved = self.clients.move_client(shared_id, own_id)
            if is_moved:
                self.placements.move_client_layouts(shared_id, own_id)
                self.window_paths.move_client_paths(shared_id, own_id)
            else:
                self.placements.delete_client_layouts(shared_id)
                self.window_paths.delete_client_paths(shared_id)
        logger.info(
            "{} the record of user {} under browser {} ({} is their client of it)",
            "Moved" if is_moved else "Dropped",
            record.user_id,
            browser_id,
            own_id,
        )

    def arrive_client(self, client_id: ClientId, identity: RequestIdentity) -> ClientArrivalOutcome | None:
        """Where a client whose shell page just loaded lands (desktop plan section 3.10): the owner and anonymous
        clients follow the rule of contracts.md section 4.3; a signed-in visitor lands on the desktop made for them,
        seeded from the first desktop on their first arrival (and again, with a notice, if it has since been deleted
        or is no longer theirs), while a returning client of theirs keeps the desktop it was on. The first client of
        a person to arrive while a desktop import still carries their arrangement starts from it: their layouts and
        window paths, and, for the owner, the desktop they were last on. None while the workspace has no desktop."""
        now = datetime.now(timezone.utc)
        user_id = visiting_user_id(identity)
        # The profile (what the desktop made for a visitor is named after) is resolved before the lock: it may be a
        # fetch, bounded but slow, and nobody else's arrival should wait on it.
        profile = self.profiles.resolve(user_id, now) if user_id is not None else None
        # The whole read-decide-write runs under the state lock (re-entrant, so the stores' own takes nest): two
        # arrivals of one new user at once (a browser restoring its tabs) must not both seed a desktop for them.
        with STATE_FILES_LOCK:
            desktops = self.list_desktops()
            record = self.clients.get_client(client_id)
            shared_landing = resolve_active_desktop(record, desktops)
            if shared_landing is None:
                return None
            if record is None:
                arranged_landing = self._take_up_carried_arrangement(client_id, identity, desktops, now)
                if arranged_landing is not None:
                    shared_landing = arranged_landing
            outcome = (
                self._land_visiting_user(user_id, identity, profile, record, desktops, now)
                if user_id is not None
                else ClientArrivalOutcome(desktop_id=shared_landing, created_desktop=None, replaced_desktop_name=None)
            )
            recorded = self.clients.record_arrival(
                client_id, user_id, participant_key_of(identity), outcome.desktop_id, now
            )
        self.lifecycle.mark_visited()
        if outcome.created_desktop is not None:
            self.broadcast_desktops_updated()
        # A client that already had a record may have other windows open on the desktop it was moved off.
        if record is not None and recorded.is_active_desktop_changed:
            self.broadcaster.broadcast_active_desktop_changed(
                str(client_id), str(outcome.desktop_id), recorded.record.desktop_revision, None
            )
        return outcome

    def _take_up_carried_arrangement(
        self, client_id: ClientId, identity: RequestIdentity, desktops: Sequence[Desktop], now: datetime
    ) -> DesktopId | None:
        """Start a client arriving for the first time from its person's arrangement a desktop import carried, when
        one is still carried, which no other browser of theirs then takes up, and answer the desktop that person was
        last on (None with no arrangement, or when that desktop is gone). Runs under the state lock."""
        participant = arrangement_participant_of_identity(identity)
        if participant is None:
            return None
        arrangement = self.carried_arrangements.take(participant, now)
        if arrangement is not None:
            logger.info(
                "Client {} starts from the arrangement {} had in the imported desktops", client_id, participant
            )
        return self._take_up_arrangement(client_id, arrangement, desktops, now)

    def _land_visiting_user(
        self,
        user_id: UserId,
        identity: RequestIdentity,
        profile: UserProfile | None,
        record: ClientRecord | None,
        desktops: Sequence[Desktop],
        now: datetime,
    ) -> ClientArrivalOutcome:
        """Where a visiting user's client lands, with the user's record brought up to date: the desktop made for
        them, seeded now when they have none or when the one they had has been deleted (which the outcome names),
        unless the client is a returning one of theirs, which keeps the desktop it was on. Runs under the state lock.

        The recorded desktop counts as theirs only while they own it: their record keeps naming its id after the
        owner deletes it, and a desktop the owner makes later may take that id, which would land them viewing
        somebody else's desktop with nowhere for "Stop viewing" to go."""
        known = self.users.get_user(user_id)
        desktop_by_id = {desktop.id: desktop for desktop in desktops}
        recorded_desktop = desktop_by_id.get(known.desktop_id) if known is not None else None
        own_desktop = (
            recorded_desktop
            if recorded_desktop is not None and is_desktop_owned_by(recorded_desktop, identity)
            else None
        )
        created: Desktop | None = None
        replaced_desktop_name: str | None = None
        if own_desktop is not None:
            kept = desktop_kept_by_returning_client(record, user_id, desktop_by_id.keys())
            landing = kept if kept is not None else own_desktop.id
        else:
            created = self._create_desktop_for_user(identity, profile, desktops, now)
            own_desktop = created
            landing = created.id
            replaced_desktop_name = known.desktop_name if known is not None else None
        # The record carries the desktop's name as it stands at this arrival, so a notice after a deletion names
        # the desktop as the user last saw it, renames included.
        self.users.record_user(
            UserRecord(
                user_id=user_id,
                desktop_id=own_desktop.id,
                desktop_name=own_desktop.name,
                email=identity.email,
                display_name=profile.display_name if profile is not None else None,
                last_seen=now,
            )
        )
        return ClientArrivalOutcome(
            desktop_id=landing, created_desktop=created, replaced_desktop_name=replaced_desktop_name
        )

    def _create_desktop_for_user(
        self, identity: RequestIdentity, profile: UserProfile | None, desktops: Sequence[Desktop], now: datetime
    ) -> Desktop:
        """A desktop named after the user (their profile's display name, else their email's local part), seeded from
        the first desktop (its shortcuts, wallpaper, and windows as new windows), with the next free glyph and that
        glyph's colour, and owned by the user (the multiplayer spec, section 8.1)."""
        name = desktop_name_for_user(profile.display_name if profile is not None else None, identity.email, desktops)
        glyph = next_glyph_index([desktop.glyph for desktop in desktops])
        source = desktops[0]
        seeded = desktop_seeded_from(
            source,
            slugify_desktop_name(name),
            name,
            DESKTOP_GLYPH_COLORS[glyph],
            glyph,
            [mint_window_id() for _ in source.windows],
            now,
            desktop_owner_of(identity),
        )
        rows = self._registry_rows()
        created = self.desktops.add_desktop(seeded, default_shortcut_targets_on(seeded, rows), rows)
        logger.info(
            "Seeded desktop {!r} for user {} from {!r} ({} shortcut(s), {} window(s))",
            created.name,
            identity.user_id,
            source.name,
            len(created.shortcuts),
            len(created.windows),
        )
        return created

    def set_client_entry_presentation(
        self, client_id: ClientId, app: AppName, presentation: EntryPresentation
    ) -> ClientRecord:
        """Store how a recorded client shows one pinned entry and tell that client's windows; raises
        ClientNotFoundError."""
        record = self.clients.set_entry_presentation(client_id, app, presentation, datetime.now(timezone.utc))
        self.broadcaster.broadcast_client_entries_changed(str(record.id), entries_wire_json(record.entries))
        return record

    def record_client_shown(self, client_id: ClientId, window_id: WindowId | None) -> ClientRecord:
        """Record what a client's phone layout now shows: a window some desktop holds, or its home grid for None.
        Raises WindowNotFoundError for a window no desktop holds, and ClientNotFoundError."""
        # Checked and recorded under one hold of the lock, so a close either lands first (and this is a 404) or
        # drops the entry after it is recorded.
        with STATE_FILES_LOCK:
            if window_id is not None and not any(
                find_window(desktop, window_id) is not None for desktop in self.list_desktops()
            ):
                raise WindowNotFoundError(str(window_id))
            return self.clients.record_shown(client_id, window_id, datetime.now(timezone.utc))

    def record_client_viewport(self, client_id: ClientId, viewport: Viewport) -> ClientRecord:
        """Record the backdrop size a client's desktop layout reported (the multiplayer spec, section 8.3); raises
        ClientNotFoundError."""
        return self.clients.set_viewport(client_id, viewport, datetime.now(timezone.utc))

    def active_desktop_of_client(self, client_id: str) -> DesktopId | None:
        """The desktop a client is on by the rule of desktop contracts.md section 4.3; None with no desktops."""
        return resolve_active_desktop(self.clients.get_client(client_id), self.list_desktops())

    def record_client_seen(self, client_id: ClientId) -> ClientRecord:
        """Stamp a recorded client as seen without moving it (a following ``client_state`` report); raises
        ClientNotFoundError."""
        return self.clients.record_seen(client_id, datetime.now(timezone.utc))

    def record_client_report(self, report: ClientStateReport) -> ClientReportOutcome:
        """Record a ``client_state`` report and announce what moved; a report naming a desktop that no longer exists
        lands the client on the first desktop instead (desktop plan section 3.5), and a superseded report (made before
        a move its page had not heard of) is neither recorded nor announced."""
        desktops = self.list_desktops()
        resolved = report
        if desktops and report.active_desktop not in {desktop.id for desktop in desktops}:
            resolved = report.model_copy_update(to_update(report.field_ref().active_desktop, desktops[0].id))
        is_redirected = resolved is not report
        outcome = self.clients.record_report(resolved, datetime.now(timezone.utc), is_redirected=is_redirected)
        # Only a report that moved the stored desktop, or that was redirected off a desktop that no longer exists,
        # is broadcast; a superseded one is not, even when redirected.
        if outcome.is_active_desktop_changed or (is_redirected and not outcome.is_superseded):
            self.broadcaster.broadcast_active_desktop_changed(
                str(report.client_id),
                str(outcome.record.active_desktop),
                outcome.record.desktop_revision,
                report.report_id,
            )
        return outcome


@pure
def _installed_theme_choices(
    body: DesktopImportBody, catalog: ThemeCatalog
) -> tuple[ThemeChoices, tuple[UninstalledTheme, ...]]:
    """An import's theme choices that this workspace can wear, and the ones it cannot, which wear the standard
    theme instead."""
    named: list[tuple[DesktopId | None, str]] = [
        *([(None, body.default_theme)] if body.default_theme is not None else []),
        *body.theme_by_desktop_id.items(),
    ]
    installed = {
        desktop_id: ThemeId(theme) for desktop_id, theme in named if catalog.find_available(theme) is not None
    }
    choices = ThemeChoices(
        default=installed.get(None),
        theme_by_desktop_id={desktop_id: theme for desktop_id, theme in installed.items() if desktop_id is not None},
    )
    uninstalled = tuple(
        UninstalledTheme(desktop_id=desktop_id, theme=theme)
        for desktop_id, theme in named
        if desktop_id not in installed
    )
    return choices, uninstalled


def _count_windows_by_app(desktops: DesktopStore) -> Counter[str]:
    """How many windows across every desktop show each app (minimized, pinned, and pulled-out ones included), in
    one read of the desktops; what the lifecycle manager's no-window rule counts."""
    return Counter(str(window.app) for desktop in desktops.list_desktops() for window in desktop.windows)


def _under_repo_root(directory: Path, repo_root: Path) -> Path:
    """A configured directory as an absolute path, a relative one naming a place under the served tree.

    Every consumer must agree on where a directory is. A relative path does not carry that
    agreement: ``Path``'s own calls resolve it against the process's working directory, while
    Flask's ``send_file`` resolves it against the app's root path, so a listing route and a
    serve route reading one configured directory read two different places.
    """
    return directory if directory.is_absolute() else repo_root.resolve() / directory


def build_shell_state(
    state_directory: Path,
    registry_path: Path,
    broadcaster: WebSocketBroadcaster,
    inventory: AppInventory | None = None,
    wallpaper_files_directory: Path = DEFAULT_WALLPAPER_FILES_DIRECTORY,
    avatar_catalog_directory: Path = DEFAULT_AVATAR_CATALOG_DIRECTORY,
    agent_events_path: Path | None = None,
    background_tasks_root: Path | None = None,
    repo_root: Path = WORKSPACE_ROOT_DIRECTORY,
    profiles: ProfileResolver | None = None,
    launch_poster: LaunchPoster | None = None,
    on_registry_read: Callable[[Sequence[RegistryRow]], None] | None = None,
    is_lifecycle_enabled: bool = False,
    resource_notifier: ResourceNotifierInterface | None = None,
    no_windows_grace_seconds: float = NO_WINDOWS_GRACE_SECONDS,
    idle_sweep_interval_seconds: float = IDLE_SWEEP_INTERVAL_SECONDS,
) -> ShellState:
    """Wire the shell's collaborators over ``state_directory``; ``inventory`` is injectable for tests (and
    ``on_registry_read``, what the built inventory tells every registry read, is the production shell's services
    event writer), and either way the shell's desktop reconcile listens to its registry changes;
    ``agent_events_path`` (the mngr observer's file the avatar's mood is read from) and ``background_tasks_root``
    (the chats' background task markers, which keep the mood working while a chat is busy) default to the ones the
    environment names; ``repo_root`` (the workspace the update notice's record and script, the share materials the
    lifecycle manager reads the per-app grants from, and the theme folders the catalog is read from and watched in,
    live under) is the served tree by default; ``profiles`` (the resolver the composition root shares with presence)
    defaults to one that can reach
    no connector, so a shell built without one names visitors by email; ``launch_poster`` (how a POST launch path
    is asked for its page) defaults to the loopback POST; ``is_lifecycle_enabled`` is whether the lifecycle
    manager owns the live workspace's apps, sweeping them and waking one for a POST launch (the production shell's
    yes; a preview's and a test's no, so neither starts a live app or parks a port by accident), and the two
    timings are the manager's grace period and idle sweep interval, which a test shortens;
    ``resource_notifier`` is where the resource gauge tells the user of a warning or a stopped program (the
    production shell's Imbue Studio feed; None in a preview or a test, which tell nobody and leave no notice for
    the agents either)."""
    app_theming = AppThemingStore(state_directory=state_directory)
    stop_ledger = read_shed_ledger_stops()
    resolved_inventory = (
        inventory
        if inventory is not None
        else AppInventory(
            registry_path=registry_path,
            broadcaster=broadcaster,
            theming_off=app_theming.read,
            on_registry_read=on_registry_read,
            share_domain_path=_under_repo_root(DEFAULT_SHARE_DOMAIN_PATH, repo_root),
        )
    )
    desktops = DesktopStore(state_directory=state_directory)
    share_grants = ShareGrantsReader(
        share_env_path=_under_repo_root(DEFAULT_SHARE_ENV_PATH, repo_root),
        share_grants_path=_under_repo_root(DEFAULT_SHARE_GRANTS_PATH, repo_root),
    )
    share_identities = ShareIdentitiesReader(
        share_identities_path=_under_repo_root(DEFAULT_SHARE_IDENTITIES_PATH, repo_root)
    )
    agent_grants = AgentGrantsReader(agent_grants_path=_under_repo_root(DEFAULT_AGENT_GRANTS_PATH, repo_root))
    shell = ShellState(
        state_directory=state_directory,
        inventory=resolved_inventory,
        lifecycle=build_app_lifecycle_manager(
            resolved_inventory,
            is_lifecycle_enabled,
            lambda: _count_windows_by_app(desktops),
            share_grants.granted_app_names,
            no_windows_grace_seconds=no_windows_grace_seconds,
            idle_sweep_interval_seconds=idle_sweep_interval_seconds,
        ),
        desktops=desktops,
        app_theming=app_theming,
        placements=PlacementStore(state_directory=state_directory),
        window_paths=WindowPathStore(state_directory=state_directory),
        wallpaper_files_directory=_under_repo_root(wallpaper_files_directory, repo_root),
        clients=ClientStore(state_directory=state_directory),
        users=UserStore(state_directory=state_directory),
        carried_arrangements=CarriedArrangementStore(state_directory=state_directory),
        profiles=profiles
        if profiles is not None
        else ProfileResolver(
            cache_directory=state_directory / "profiles", share_env_path=state_directory / "share.env"
        ),
        activity=ClientActivityLog(events_path=state_directory / CLIENT_ACTIVITY_EVENTS_PATH),
        share_grants=share_grants,
        share_identities=share_identities,
        agent_grants=agent_grants,
        broadcaster=broadcaster,
        avatar_catalog=AvatarCatalogStore(directory=_under_repo_root(avatar_catalog_directory, repo_root)),
        avatar_selection=AvatarSelectionStore(state_directory=state_directory),
        tour=TourStore(state_directory=state_directory),
        resource_gauge=ResourceGaugeMonitor(
            settings_store=ResourceGaugeSettingsStore(state_directory=state_directory),
            delivery_store=DeliveryStore(state_directory=state_directory),
            read_readings=lambda: read_resource_readings(repo_root.resolve()),
            read_stops=stop_ledger.read,
            notifier=resource_notifier,
            push=lambda view: broadcaster.broadcast_resource_gauge_changed(view.model_dump(mode="json")),
            agent_notice_path=state_directory / AGENT_NOTICE_FILENAME if resource_notifier is not None else None,
        ),
        avatar_status=AvatarStatusReader(
            events_path=agent_events_path if agent_events_path is not None else agent_events_path_from_environment(),
            background_tasks_root=background_tasks_root
            if background_tasks_root is not None
            else background_tasks_root_from_environment(),
            broadcaster=broadcaster,
        ),
        update_notice=UpdateNoticeWatch(repo_root=repo_root, broadcaster=broadcaster),
        themes=CachingThemeCatalogLoader(repo_root=repo_root.resolve()),
        repo_root=repo_root.resolve(),
        launch_poster=launch_poster if launch_poster is not None else post_launch,
    )
    resolved_inventory.add_registry_change_listener(shell.reconcile_desktops_with_registry)
    return shell
