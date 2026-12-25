"""``ShellState``: everything the shell's routes and WebSocket loop share, built in ``main.py`` (or by a test)."""

import os
import threading
import time
from collections import Counter
from collections.abc import Callable
from collections.abc import Mapping
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Final
from typing import assert_never

from app_manifest.errors import AppManifestError
from app_manifest.manifest import LaunchPathMethod
from app_manifest.manifest import LocationScope
from app_manifest.manifest import WindowSettings
from app_manifest.primitives import AppName
from app_manifest.primitives import LaunchPathId
from app_manifest.registry import RegistryLaunchPath
from app_manifest.registry import RegistryRow
from app_manifest.user_apps import user_built_app_names
from loguru import logger
from onboarding_activity.items import OnboardingItem
from onboarding_activity.items import done_marker
from onboarding_activity.items import is_item_done
from onboarding_activity.markers import MarkerUnreadableError
from onboarding_activity.markers import marker_dir
from pydantic import Field
from pydantic import PrivateAttr
from pydantic import field_validator
from watchdog.observers.api import BaseObserver
from workspace_layout.ops import FirstChatSuggestionReport
from workspace_layout.ops import OpRequester
from workspace_layout.ops import ProviderActivityReport
from workspace_layout.ops import requester_spelling
from workspace_layout.primitives import ClientId
from workspace_layout.primitives import DesktopId
from workspace_layout.primitives import IfPresent
from workspace_layout.primitives import ParticipantKey
from workspace_layout.primitives import ProviderActivityKind
from workspace_layout.primitives import ShowOutcome
from workspace_layout.primitives import UserId
from workspace_layout.primitives import WindowId
from workspace_layout.primitives import WindowPage
from workspace_layout.primitives import WindowPath
from workspace_layout.primitives import WindowTitle
from workspace_layout.records import ClientRecord
from workspace_layout.records import Desktop
from workspace_layout.records import DesktopLayout
from workspace_layout.records import DesktopShortcut
from workspace_layout.records import DesktopView
from workspace_layout.records import EntryPresentation
from workspace_layout.records import ShortcutView
from workspace_layout.records import StoredWindowPath
from workspace_layout.records import Viewport
from workspace_layout.records import Window
from workspace_layout.records import WindowView
from workspace_profile.snapshot import SNAPSHOT_RELATIVE_PATH
from workspace_themes.catalog import CachingThemeCatalogLoader
from workspace_themes.contract import WORKSPACE_COLOR_STATE_PATH
from workspace_themes.interfaces import ThemeCatalogLoaderInterface

from imbue.app_sdk.identity import RequestIdentity
from imbue.app_sdk.identity import is_owner_participant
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
from imbue.system_interface.file_watch import start_tree_watch
from imbue.system_interface.file_watch import stop_file_watch
from imbue.system_interface.profiles import DEFAULT_SHARE_ENV_PATH
from imbue.system_interface.profiles import ProfileResolver
from imbue.system_interface.profiles import UserProfile
from imbue.system_interface.shell.app_lifecycle import AppLifecycleManager
from imbue.system_interface.shell.app_lifecycle import IDLE_SWEEP_INTERVAL_SECONDS
from imbue.system_interface.shell.app_lifecycle import NO_WINDOWS_GRACE_SECONDS
from imbue.system_interface.shell.app_lifecycle import build_app_lifecycle_manager
from imbue.system_interface.shell.app_theming import AppThemingStore
from imbue.system_interface.shell.attention import AttentionWindowStore
from imbue.system_interface.shell.client_activity import ClientActivityLog
from imbue.system_interface.shell.clients import CLIENT_RETENTION
from imbue.system_interface.shell.clients import ClientStore
from imbue.system_interface.shell.clients import client_id_of_browser
from imbue.system_interface.shell.clients import client_id_of_participant
from imbue.system_interface.shell.clients import entries_wire_json
from imbue.system_interface.shell.clients import is_owner_client
from imbue.system_interface.shell.close_hints import WindowClosedHintPost
from imbue.system_interface.shell.close_hints import post_window_closed_hint
from imbue.system_interface.shell.close_hints import window_closed_hint
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.data_types import BrowserArrivalOutcome
from imbue.system_interface.shell.data_types import ChecklistItemClickedReport
from imbue.system_interface.shell.data_types import ClientArrivalOutcome
from imbue.system_interface.shell.data_types import ClientDesktopView
from imbue.system_interface.shell.data_types import ClientReportOutcome
from imbue.system_interface.shell.data_types import ClientStateReport
from imbue.system_interface.shell.data_types import DesktopDeleteOutcome
from imbue.system_interface.shell.data_types import GettingStartedActionReport
from imbue.system_interface.shell.data_types import LaunchOutcome
from imbue.system_interface.shell.data_types import LaunchRequest
from imbue.system_interface.shell.data_types import OnboardingActivity
from imbue.system_interface.shell.data_types import PlacementsEditOutcome
from imbue.system_interface.shell.data_types import PlacementsSaveRequest
from imbue.system_interface.shell.data_types import ShortcutNames
from imbue.system_interface.shell.data_types import ShownWindow
from imbue.system_interface.shell.data_types import TourCardShownReport
from imbue.system_interface.shell.data_types import TourEndedReport
from imbue.system_interface.shell.data_types import TourPausedReport
from imbue.system_interface.shell.data_types import TourStartedReport
from imbue.system_interface.shell.data_types import UserRecord
from imbue.system_interface.shell.data_types import WindowInputReport
from imbue.system_interface.shell.data_types import WindowOpenOutcome
from imbue.system_interface.shell.data_types import WindowOpenRequest
from imbue.system_interface.shell.data_types import desktop_view
from imbue.system_interface.shell.data_types import effective_launch_paths
from imbue.system_interface.shell.data_types import effective_window
from imbue.system_interface.shell.data_types import shortcut_views
from imbue.system_interface.shell.data_types import stoppable_program_of
from imbue.system_interface.shell.data_types import window_view
from imbue.system_interface.shell.desktop_document import BackdropSize
from imbue.system_interface.shell.desktop_document import choose_show_target
from imbue.system_interface.shell.desktop_document import desktop_seeded_from
from imbue.system_interface.shell.desktop_document import find_window
from imbue.system_interface.shell.desktop_document import find_window_at
from imbue.system_interface.shell.desktop_document import focused_window_id
from imbue.system_interface.shell.desktop_document import pinned_apps
from imbue.system_interface.shell.desktop_document import pinned_window
from imbue.system_interface.shell.desktop_document import placement_of
from imbue.system_interface.shell.desktop_document import require_window
from imbue.system_interface.shell.desktop_document import seed_shortcuts
from imbue.system_interface.shell.desktop_document import shortcut_targets_on
from imbue.system_interface.shell.desktop_document import with_declared_windows_placed
from imbue.system_interface.shell.desktop_document import with_pinned_windows_placed
from imbue.system_interface.shell.desktop_document import with_window_placed_on_open
from imbue.system_interface.shell.desktop_document import with_window_raised
from imbue.system_interface.shell.desktop_document import with_windows_side_by_side
from imbue.system_interface.shell.desktops import DESKTOP_GLYPH_COLORS
from imbue.system_interface.shell.desktops import DesktopStore
from imbue.system_interface.shell.desktops import desktop_kept_by_returning_client
from imbue.system_interface.shell.desktops import desktop_name_for_user
from imbue.system_interface.shell.desktops import next_glyph_index
from imbue.system_interface.shell.desktops import resolve_active_desktop
from imbue.system_interface.shell.desktops import slugify_desktop_name
from imbue.system_interface.shell.desktops import validated_desktop_glyph
from imbue.system_interface.shell.errors import APP_UNAVAILABLE_SENTENCE
from imbue.system_interface.shell.errors import DesktopNotFoundError
from imbue.system_interface.shell.errors import DesktopValueError
from imbue.system_interface.shell.errors import InvalidShellValueError
from imbue.system_interface.shell.errors import LaunchUnavailableError
from imbue.system_interface.shell.errors import LaunchedNotOpenedError
from imbue.system_interface.shell.errors import PinnedWindowError
from imbue.system_interface.shell.errors import RefusalKind
from imbue.system_interface.shell.errors import ShellStateError
from imbue.system_interface.shell.errors import WINDOW_GONE_SENTENCE
from imbue.system_interface.shell.errors import WindowNotFoundError
from imbue.system_interface.shell.inventory import AppInventory
from imbue.system_interface.shell.inventory import DEFAULT_SHARE_DOMAIN_PATH
from imbue.system_interface.shell.launches import LaunchPoster
from imbue.system_interface.shell.launches import post_launch
from imbue.system_interface.shell.launches import resolve_launch_destination
from imbue.system_interface.shell.onboarding_facts import LOG_OWNER_ARRIVAL_FILENAME
from imbue.system_interface.shell.onboarding_facts import OnboardingFactsStore
from imbue.system_interface.shell.onboarding_facts import OwnerArrival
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
from imbue.system_interface.shell.shortcuts import ShortcutLists
from imbue.system_interface.shell.shortcuts import ShortcutStore
from imbue.system_interface.shell.shortcuts import shortcuts_shown_for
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
    desktops: DesktopStore = Field(frozen=True, description="desktops.json and desktop_themes.json")
    shortcuts: ShortcutStore = Field(
        frozen=True, description="shortcuts.json (every person's shortcuts) and default_shortcuts_offered.json"
    )
    app_theming: AppThemingStore = Field(
        frozen=True, description="app_theming.json: the themeable apps whose theming the user turned off"
    )
    placements: PlacementStore = Field(frozen=True, description="The per-client layouts of each desktop")
    window_paths: WindowPathStore = Field(
        frozen=True, description="The per-client paths and titles of independent windows"
    )
    attention: AttentionWindowStore = Field(
        frozen=True, description="The per-client windows an app's or agent's show put up that nobody has touched since"
    )
    wallpaper_files_directory: Path = Field(
        frozen=True, description="Where the workspace's own wallpaper files are read from, as an absolute path"
    )
    clients: ClientStore = Field(frozen=True, description="clients.json")
    users: UserStore = Field(frozen=True, description="users.json: the desktop made for each signed-in visitor")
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
    onboarding_facts: OnboardingFactsStore = Field(
        frozen=True, description="onboarding_facts.json: the onboarding facts already written to the activity log"
    )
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
    _marker_watch: BaseObserver | None = PrivateAttr(default=None)
    _onboarding_facts_lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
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
        # A marker is set by whoever notices its fact (this shell, the chat app, a skill's script), so the watch
        # is how the shell learns that an onboarding item became done.
        marker_directory = marker_dir(os.environ)
        try:
            marker_directory.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning("Could not prepare the onboarding marker directory: {}", e)
        else:
            self._marker_watch = start_tree_watch(marker_directory, self.record_onboarding_facts)
        self.record_onboarding_facts()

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
        if self._marker_watch is not None:
            stop_file_watch(self._marker_watch)
            self._marker_watch = None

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
        """Drop every client unseen for the retention period, together with the layouts it owns (desktop contracts.md section 4.3)."""
        now = datetime.now(timezone.utc)
        pruned = self.clients.prune_unseen(now)
        for client_id in pruned:
            removed = self.placements.delete_client_layouts(client_id)
            is_paths_file_removed = self.window_paths.delete_client_paths(client_id)
            is_attention_forgotten = self.attention.forget_client(client_id)
            logger.info(
                "Pruned client {} unseen for {} days ({} layout file(s), window paths file removed: {}, attention "
                "entries removed: {})",
                client_id,
                CLIENT_RETENTION.days,
                removed,
                is_paths_file_removed,
                is_attention_forgotten,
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
        and every desktop and every person's shortcuts reconciled with the registry (``_reconcile_desktops_with``).
        The shortcuts are made before the default desktop is, so a fresh workspace's owner starts with the standard
        set, seeded from the apps that are actually registered (desktop plan section 3.2), rather than with the list
        of a desktop that never held one."""
        if not self.inventory.is_registry_read:
            self._ensure_shortcut_lists(None)
            return self.desktops.list_desktops()
        with STATE_FILES_LOCK:
            rows = self._registry_rows()
            self._ensure_shortcut_lists(lambda: seed_shortcuts(rows))
            self.desktops.ensure_default()
            return list(self._reconcile_desktops_with(rows))

    def _ensure_shortcut_lists(self, seed: Callable[[], tuple[DesktopShortcut, ...]] | None) -> None:
        """Make every person's shortcuts when none are on file (``ShortcutStore.ensure_lists``): converted once from
        the lists the desktops held, else the standard set for the workspace owner when there is a ``seed``."""
        outcome = self.shortcuts.ensure_lists(self.desktops.read_retired_shortcuts, seed)
        if outcome.is_written:
            self._announce_shortcuts(outcome.lists)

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
        """Every person's shortcuts holding none of an unregistered app and each registered app's default shortcuts
        not yet offered (desktop plan section 3.2), and every desktop holding one pinned window per pinned app
        (pinned-taskbar-entries plan section 3.2). A reconcile that wrote is announced once, after it, so nothing
        here recurses into itself. Callers hold the state lock and read ``rows`` under it."""
        shortcuts_outcome = self.shortcuts.reconcile_with(rows)
        self._record_shortcut_names(shortcuts_outcome.lists)
        if shortcuts_outcome.is_written:
            self.broadcaster.broadcast_shortcuts_updated(self.shortcut_views_by_person(shortcuts_outcome.lists))
        pinned_outcome = self.desktops.ensure_pinned_windows(pinned_apps(rows), datetime.now(timezone.utc))
        if pinned_outcome.is_written:
            self.broadcaster.broadcast_desktops_updated(self.desktop_views(pinned_outcome.desktops))
        return pinned_outcome.desktops

    def _announce_shortcuts(self, lists: ShortcutLists) -> None:
        """Tell every window every person's shortcuts as they now stand, their names recorded first so the push
        carries them."""
        self._record_shortcut_names(lists)
        self.broadcaster.broadcast_shortcuts_updated(self.shortcut_views_by_person(lists))

    def _record_shortcut_names(self, lists: ShortcutLists) -> None:
        """Keep what each shortcut's app and launch path are called while the app is registered, so a window still
        showing a shortcut whose app has left the app list can name it. Nothing is recorded while no list stands: the
        shell reads the registry as it starts, before a read of the desktops makes the lists, and the names on file
        then are those of the shortcuts the lists are converted from. A record that cannot be written is logged: the
        names are a courtesy, and the next reconcile records them again."""
        if not lists:
            return
        entry_by_name = {str(entry.row.name): entry for entry in self.inventory.entries()}
        known: list[ShortcutNames] = []
        targets = shortcut_targets_on(lists.values())
        for target in targets:
            entry = entry_by_name.get(str(target.app))
            label = (
                None
                if entry is None
                else next((path.label for path in effective_launch_paths(entry.row) if path.id == target.launch), None)
            )
            if entry is not None and label is not None:
                known.append(
                    ShortcutNames(
                        app=target.app, launch=target.launch, app_display_name=entry.display_name, launch_label=label
                    )
                )
        try:
            self.desktops.record_shortcut_names(known, targets)
        except ShellStateError as e:
            logger.warning("Could not record the names of the shortcuts: {}", e)

    def create_desktop(self, name: str, color: str | None, glyph: int | None, identity: RequestIdentity) -> Desktop:
        """Register a desktop born with one pinned window per pinned app, owned by the requester (the multiplayer
        spec, section 8.1: no owner for the workspace owner's), and tell everyone. With no colour or glyph it gets
        the next free glyph and that glyph's colour, as a visitor's does. It holds no shortcuts: its backdrop draws
        its owner's (the per-person desktop icons plan)."""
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
                [pinned_window(app_pin, now) for app_pin in pinned_apps(rows)],
                desktop_owner_of(identity),
            )
        self.broadcast_desktops_updated()
        return desktop

    def reorder_desktops(self, ordered_own_ids: Sequence[DesktopId], identity: RequestIdentity) -> list[Desktop]:
        """Put the requester's own desktops in the order given (the multiplayer spec, section 8.2) and tell
        everyone; raises DesktopValueError for an order that is not exactly their own desktops."""
        reordered = self.desktops.reorder_desktops(ordered_own_ids, identity)
        self.broadcast_desktops_updated()
        return reordered

    def require_app_entry(self, app: str) -> AppInventoryEntry:
        """The inventory entry of a registered app; raises DesktopValueError (a 400) for any other name."""
        entry = self.inventory.entry(app)
        if entry is None:
            raise DesktopValueError(
                f"No registered app named {app!r}",
                user_facing_message=APP_UNAVAILABLE_SENTENCE,
                kind=RefusalKind.APP_UNAVAILABLE,
            )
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
            # The label of a launch path the app no longer declares is only the frontend's to know; it words the
            # refusal with it, and this sentence is for any other reader.
            raise DesktopValueError(
                f"App {str(entry.row.name)!r} declares no launch path {str(launch)!r}",
                user_facing_message=f"{entry.display_name} no longer offers that, so nothing was changed.",
                kind=RefusalKind.LAUNCH_PATH_GONE,
            )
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

    def bring_up_stopped_app(self, app: AppName) -> None:
        """Start a stoppable app that is stopped and wait for it to answer, so a window opened on it next loads the
        app and not the loading page its parked port answers with (the stop-when-no-windows spec, section 5.6).
        Nothing for an app that is running or that the workspace cannot start, nor when the lifecycle manager does
        not own the live workspace's apps (a preview's). An app that does not come up in time is left as the wake
        left it, started and not answering yet or still stopped: a window opened on it reloads until the app
        answers, as a window of any stopped app does."""
        entry = self.inventory.entry(str(app))
        if entry is None or entry.is_running or not self.lifecycle.is_enabled:
            return
        if stoppable_program_of(entry, self.inventory.entries()) is None:
            return
        started_at = time.monotonic()
        is_up = self.lifecycle.wake_and_wait(entry)
        waited_seconds = time.monotonic() - started_at
        if is_up:
            logger.info("Brought up {} before a window of it was shown, in {:.1f}s", app, waited_seconds)
        else:
            logger.warning(
                "Gave up waiting for {} to answer before a window of it was shown, after {:.1f}s", app, waited_seconds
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
        is_for_attention: bool,
    ) -> ShownWindow:
        """Put ``path`` of ``app`` on the client's screen by the ``show`` op's rule (desktop contracts.md section 8,
        ``choose_show_target``): a window already at the path raised (on the given desktop, or on any desktop when
        ``is_every_desktop_searched``), else a window on a page in ``repoint`` or the app's pinned window navigated
        there, unless it holds an earlier show the person has not touched, else a new window opened on the desktop
        (placed minimized for the client when ``is_minimized``, as an open is); a pulled-out window is left where it
        is. ``is_for_attention`` (an app's or an agent's show, not the person's own click) records the window as
        holding something they have not seen yet (contracts.md section 4.4a)."""
        self.require_app_entry(str(app))
        others = (
            [self._client_desktop_view(other, client_id) for other in self.list_desktops() if other.id != desktop.id]
            if is_every_desktop_searched
            else []
        )
        choice = choose_show_target(
            self._client_desktop_view(desktop, client_id),
            others,
            app,
            path,
            showing,
            repoint,
            self.attention.unattended_window_ids(client_id),
        )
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
        if is_for_attention:
            self._hold_for_attention(client_id, window_id)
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
        spec, section 9.2).

        Once the page is resolved the app has acted on the launch (a POST launch may have started a chat), so a
        state write that fails after that does not fail the launch: a window that shows the page is answered as
        the client should see it, with the write's kind as ``unsaved``; with no such window the launch raises
        LaunchedNotOpenedError rather than inviting a second launch."""
        desktop = self.get_desktop(desktop_id)
        entry = self.require_app_entry(str(request.app))
        launch_path = self.require_launch_path(entry, request.launch)
        aimed: Window | None = None
        window_path: WindowPath | None = None
        if request.target.kind is LaunchTargetKind.WINDOW:
            aimed = self._launch_target_window(desktop, request)
            window_path = aimed.path if request.target.sends_window_path else None
        beside = (
            require_window(desktop, request.target.beside)
            if request.target.kind is LaunchTargetKind.SHOW and request.target.beside is not None
            else None
        )
        path = self.launch_destination(entry, launch_path, request.params, request.client_id, desktop.id, window_path)
        windows_before = {window.id for window in desktop.windows}
        try:
            return self._land_launch(desktop, request, path, aimed, beside)
        except ShellStateError as e:
            logger.opt(exception=e).warning(
                "{} took a launch, but the shell could not record its window", entry.row.name
            )
            window = self._window_showing_launch(desktop.id, request, path, aimed, windows_before)
            if window is None:
                raise _launched_not_opened(entry, launch_path, e) from e
            is_new = window.id not in windows_before
            if is_new:
                self.broadcast_desktops_updated()
            return LaunchOutcome(window=window, path=path, is_new=is_new, unsaved=e.kind)

    def _launch_target_window(self, desktop: Desktop, request: LaunchRequest) -> Window:
        """The window a ``window`` target names, as the requesting client sees it; refused as gone when the desktop has
        no such window or it shows another app."""
        assert request.target.window_id is not None, "a window target names its window"
        window = find_window(desktop, request.target.window_id)
        if window is None:
            raise WindowNotFoundError(
                str(request.target.window_id),
                user_facing_message=WINDOW_GONE_SENTENCE,
                kind=RefusalKind.WINDOW_GONE,
                is_routine=True,
            )
        if window.app != request.app:
            raise DesktopValueError(
                f"Window {str(window.id)} shows {str(window.app)!r}, not {str(request.app)!r}",
                user_facing_message=WINDOW_GONE_SENTENCE,
                kind=RefusalKind.WINDOW_GONE,
                is_routine=True,
            )
        return effective_window(window, self.read_window_paths(desktop, request.client_id).get(window.id))

    def _land_launch(
        self, desktop: Desktop, request: LaunchRequest, path: WindowPath, aimed: Window | None, beside: Window | None
    ) -> LaunchOutcome:
        """Put the launched page on screen for the target, writing the shell's state for it."""
        match request.target.kind:
            case LaunchTargetKind.NEW | LaunchTargetKind.FOCUS:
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
                assert aimed is not None, "a window target's window is found before the launch"
                navigated = self.report_window_location(desktop.id, aimed.id, request.client_id, path, aimed.title)
                return LaunchOutcome(window=navigated, path=path, is_new=False)
            case LaunchTargetKind.SHOW:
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
                    is_for_attention=False,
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

    def _window_showing_launch(
        self,
        desktop_id: DesktopId,
        request: LaunchRequest,
        path: WindowPath,
        aimed: Window | None,
        windows_before: AbstractSet[WindowId],
    ) -> Window | None:
        """After a state write failed partway through landing a launch, the window that shows its page, as the client
        should see it (at ``path``, whatever was or was not written), or None when no window was put there."""
        desktop = self.get_desktop(desktop_id)
        window: Window | None
        match request.target.kind:
            case LaunchTargetKind.WINDOW:
                window = aimed
            case LaunchTargetKind.NEW:
                window = next(
                    (
                        candidate
                        for candidate in desktop.windows
                        if candidate.id not in windows_before
                        and (candidate.app, candidate.path) == (request.app, path)
                    ),
                    None,
                )
            case LaunchTargetKind.FOCUS:
                window = find_window_at(desktop, request.app, path)
            case LaunchTargetKind.SHOW:
                # The writes before the failed one changed nothing the rule reads, but the opened window itself.
                window = choose_show_target(
                    self._client_desktop_view(desktop, request.client_id),
                    [],
                    request.app,
                    path,
                    set(),
                    set(),
                    self.attention.unattended_window_ids(request.client_id),
                ).window
            case _ as unreachable:
                assert_never(unreachable)
        if window is None:
            return None
        seen = effective_window(window, self.read_window_paths(desktop, request.client_id).get(window.id))
        return seen.model_copy_update(to_update(seen.field_ref().path, path))

    def get_desktop(self, desktop_id: str) -> Desktop:
        for desktop in self.list_desktops():
            if desktop.id == desktop_id:
                return desktop
        raise DesktopNotFoundError(desktop_id)

    def broadcast_desktops_updated(self) -> None:
        self.broadcaster.broadcast_desktops_updated(self.desktop_views(self.list_desktops()))

    # Shortcuts: one list per person (the per-person desktop icons plan)

    def list_shortcuts(self) -> ShortcutLists:
        """Every person's shortcuts, by person, made and reconciled as a read of the desktops does."""
        self.list_desktops()
        return self.shortcuts.list_shortcuts()

    def shortcuts_of(self, person: ParticipantKey) -> tuple[DesktopShortcut, ...]:
        """The shortcuts a person's backdrop draws: their own, or the workspace owner's while they have none."""
        return shortcuts_shown_for(self.list_shortcuts(), person)

    def edit_shortcuts(
        self, person: ParticipantKey, transform: Callable[[tuple[DesktopShortcut, ...]], tuple[DesktopShortcut, ...]]
    ) -> tuple[DesktopShortcut, ...]:
        """Apply one edit to a person's shortcuts and tell everyone when it changed them; answers the list after it.
        Raises LayoutOpError while no list stands at all."""
        with STATE_FILES_LOCK:
            self.list_desktops()
            outcome = self.shortcuts.edit(person, transform)
        if outcome.is_written:
            self.broadcast_shortcuts_updated()
        return outcome.shortcuts

    def broadcast_shortcuts_updated(self) -> None:
        self._announce_shortcuts(self.shortcuts.list_shortcuts())

    def shortcut_views(self, shortcuts: Sequence[DesktopShortcut]) -> tuple[ShortcutView, ...]:
        """One person's shortcuts as an answer carries them: each with what its app and launch path were called."""
        return shortcut_views(shortcuts, self.desktops.read_shortcut_names())

    def shortcut_views_by_person(
        self, lists: Mapping[ParticipantKey, Sequence[DesktopShortcut]]
    ) -> dict[ParticipantKey, tuple[ShortcutView, ...]]:
        """Every person's shortcuts as the inventory and a ``shortcuts_updated`` carry them, the names read once."""
        names_by_target = self.desktops.read_shortcut_names()
        return {person: shortcut_views(shortcuts, names_by_target) for person, shortcuts in lists.items()}

    @property
    def workspace_color(self) -> WorkspaceColorKeeper:
        """The workspace colour the shell keeps for every app (docs/system/blueprint/design-system-rollout/)."""
        if self._workspace_color is None:
            host_directory = host_directory_of(os.environ)
            self._workspace_color = WorkspaceColorKeeper(
                state_path=_workspace_color_path(self.repo_root),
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
        every pinned window it has never placed at the pinned frame for its backdrop (pinned-taskbar-entries plan
        section 4.3), and every other window it has never placed at its ``open_frame`` for its backdrop, when its
        app declares one."""
        stored = self.placements.read_layout(str(desktop.id), client_id, {window.id for window in desktop.windows})
        return self._with_unplaced_windows_placed(stored, desktop, self._reported_backdrop(client_id))

    def _with_unplaced_windows_placed(
        self, layout: DesktopLayout, desktop: Desktop, backdrop: BackdropSize | None
    ) -> DesktopLayout:
        with_pinned = with_pinned_windows_placed(layout, desktop, backdrop)
        return with_declared_windows_placed(with_pinned, desktop, backdrop, self._window_settings_by_app(desktop))

    def _window_settings_by_app(self, desktop: Desktop) -> dict[AppName, WindowSettings]:
        """The ``[window]`` settings of each registered app with a window on the desktop."""
        settings_by_app: dict[AppName, WindowSettings] = {}
        for window in desktop.windows:
            entry = self.inventory.entry(str(window.app))
            if entry is not None:
                settings_by_app[window.app] = entry.row.window
        return settings_by_app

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
        # The edit starts from the layout as the client reads it, so an op's first restore of a window the client
        # never placed lands where a click's would.
        backdrop = self._reported_backdrop(client_id)
        return self.placements.edit_layout(
            desktop.id,
            client_id,
            {window.id for window in desktop.windows},
            lambda current: transform(self._with_unplaced_windows_placed(current, desktop, backdrop)),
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
        live_window_ids = {window.id for window in desktop.windows}
        before = self.placements.read_layout(desktop.id, request.client_id, live_window_ids)
        saved = self.placements.save_browser_layout(
            desktop.id,
            request.client_id,
            request.placements,
            request.base_updated_at,
            live_window_ids,
            datetime.now(timezone.utc),
        )
        if saved is not None:
            self.broadcaster.broadcast_placements_updated(
                str(desktop.id), str(request.client_id), str(request.save_id)
            )
            self._note_window_brought_forward(request.client_id, before, saved)
        return saved

    def _note_window_brought_forward(self, client_id: ClientId, before: DesktopLayout, after: DesktopLayout) -> None:
        """A browser's own save that put a window in front: the person brought it forward (its taskbar entry, its
        chrome, a launch), so what a show held there has been seen (contracts.md section 4.4a). A show's own raise is
        the shell's write, never a browser's save, and a save based on a layout older than it is refused as stale."""
        brought_forward = focused_window_id(after.placements)
        if brought_forward is None or brought_forward == focused_window_id(before.placements):
            return
        try:
            self.attention.note_attended(client_id, brought_forward, datetime.now(timezone.utc))
        except ShellStateError as e:
            logger.opt(exception=e).warning("Failed to clear the attention record of window {}", brought_forward)

    def open_window(
        self, desktop_id: str, request: WindowOpenRequest, requester: OpRequester | None
    ) -> WindowOpenOutcome:
        """Open a window of ``request.app`` at ``request.path`` on the desktop for everyone, placed at once in the
        requesting client's layout (shown, or minimized when ``request.minimized``); with ``if_present`` focus, a
        window of the app already at that exact path is answered instead, restored and raised there unless the open
        asked for minimized, in which case it is left as placed (desktop plan section 4.1). Every answer is recorded
        in the client-activity log as a ``window_opened``, with ``requester`` (an op's, None for a client's own)."""
        desktop = self.get_desktop(desktop_id)
        settings = self.require_app_entry(str(request.app)).row.window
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
        backdrop = self._reported_backdrop(request.client_id)
        placed = self._edit_placements(
            opened_on,
            request.client_id,
            lambda layout: with_window_placed_on_open(layout, window.id, is_minimized, settings, backdrop),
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
                is_owner=self._is_owner_client(client_id),
            )
        except OSError as e:
            logger.opt(exception=e).warning("Failed to record the open of window {} of {}", window.id, window.app)

    def is_known_client(self, client_id: str) -> bool:
        """Whether the shell has a record of the client or a window of it connected."""
        return self.clients.get_client(client_id) is not None or client_id in self.broadcaster.connected_client_ids()

    def _logged_client_id(self, client_id: ClientId | None) -> str:
        """The client as an event names it: its id when the shell knows the client, else empty. A caller's word for
        a client the shell has never seen is not written."""
        if client_id is None or not self.is_known_client(str(client_id)):
            return ""
        return str(client_id)

    def _is_owner_client(self, client_id: str) -> bool | None:
        """Whether the client an event names is the owner's, as it last arrived; None for an event that names no
        client, or one the shell has no record of."""
        record = self.clients.get_client(client_id) if client_id else None
        return None if record is None else is_owner_client(record)

    def _record_windows_closed(
        self,
        client_id: ClientId | None,
        desktop_id: DesktopId,
        windows: Sequence[Window],
        requester: OpRequester | None,
    ) -> None:
        """Append each close to the client-activity log; a failed append is logged and never fails the close."""
        logged_client_id = self._logged_client_id(client_id)
        is_owner = self._is_owner_client(logged_client_id)
        for window in windows:
            try:
                self.activity.append_window_closed(
                    client_id=logged_client_id,
                    desktop_id=str(desktop_id),
                    app=str(window.app),
                    window_id=str(window.id),
                    requester=requester_spelling(requester),
                    is_owner=is_owner,
                )
            except OSError as e:
                logger.opt(exception=e).warning("Failed to record the close of window {} of {}", window.id, window.app)

    def record_onboarding_activity(self, report: OnboardingActivity) -> None:
        """Record what a shell page reported of the onboarding surfaces in the client-activity log. A report is
        dropped, with a warning, when the shell does not know the client it names, or when the app a page's report
        names is not registered; a failed append is logged and never fails the report."""
        client_id = str(report.client_id)
        if not self.is_known_client(client_id):
            logger.warning("Dropped a {} report from unknown client {!r}", report.kind, client_id)
            return
        if isinstance(report, ChecklistItemClickedReport | GettingStartedActionReport):
            if self.inventory.entry(str(report.app)) is None:
                logger.warning("Dropped a {} report from unregistered app {!r}", report.kind, report.app)
                return
        try:
            match report:
                case TourStartedReport():
                    self.activity.append_tour_started(client_id, report.trigger, report.card_id)
                case TourCardShownReport():
                    self.activity.append_tour_card_shown(
                        client_id, report.card_id, report.card_index, report.card_count
                    )
                case TourPausedReport():
                    self.activity.append_tour_paused(client_id, report.card_id, report.resume_card_id)
                case TourEndedReport():
                    self.activity.append_tour_ended(
                        client_id, report.outcome, report.card_id, report.card_index, report.card_count
                    )
                case ChecklistItemClickedReport():
                    self.activity.append_checklist_item_clicked(
                        client_id, str(report.app), report.item_id, report.is_done
                    )
                case GettingStartedActionReport():
                    self.activity.append_getting_started_action(
                        client_id, str(report.app), report.action_kind, report.action_key
                    )
                case _ as unreachable:
                    assert_never(unreachable)
        except OSError as e:
            logger.opt(exception=e).warning("Failed to record a {} report of client {}", report.kind, client_id)

    def record_onboarding_facts(self) -> None:
        """Write to the client-activity log each onboarding fact that has become true since the shell last looked:
        a ``user_app_built`` for each app the user built that the registry now holds, and a ``checklist_item_done``
        for each onboarding item that is now done, by the rule the checklist itself reads
        (``onboarding_activity.items``). Each is written once per workspace (``onboarding_facts.json``). Called
        wherever a fact may have changed: as the shell starts, on a change of the registry or of the marker
        directory, and as a client arrives. A fact that cannot be read is left for the next look, and nothing here
        fails its caller."""
        with self._onboarding_facts_lock:
            recorded = self.onboarding_facts.read()
            try:
                built_app_names: tuple[AppName, ...] | None = user_built_app_names(
                    self.repo_root, self.inventory.registry_path
                )
            except AppManifestError as e:
                logger.warning("Could not read which apps the user built: {}", e)
                built_app_names = None
            new_app_names = [name for name in built_app_names or () if str(name) not in recorded.built_app_names]
            new_item_ids = [
                item
                for item in OnboardingItem
                if item.value not in recorded.done_item_ids and self._is_item_done(item, built_app_names)
            ]
            if not new_app_names and not new_item_ids:
                return
            try:
                for name in new_app_names:
                    self.activity.append_user_app_built(name)
                for item in new_item_ids:
                    self.activity.append_checklist_item_done(item)
                self.onboarding_facts.write(
                    recorded.model_copy_update(
                        to_update(
                            recorded.field_ref().built_app_names,
                            (*recorded.built_app_names, *(str(name) for name in new_app_names)),
                        ),
                        to_update(
                            recorded.field_ref().done_item_ids,
                            (*recorded.done_item_ids, *(item.value for item in new_item_ids)),
                        ),
                    )
                )
            except (OSError, ShellStateError) as e:
                logger.opt(exception=e).warning("Failed to record the onboarding facts that became true")

    def _is_item_done(self, item: OnboardingItem, built_app_names: Sequence[AppName] | None) -> bool:
        """Whether the onboarding item is done; False, for the next look to settle, when that cannot be read."""
        if done_marker(item) is None and built_app_names is None:
            return False
        try:
            return is_item_done(item, bool(built_app_names))
        except MarkerUnreadableError as e:
            logger.warning("Could not read whether the onboarding item {} is done: {}", item.value, e)
            return False

    def _record_owner_arrival(self, client_id: ClientId, identity: RequestIdentity) -> None:
        """Write the owner's first arrival to the client-activity log as an ``owner_arrived``, once per workspace
        (``onboarding_facts.json``), and only in a workspace whose first boot left ``log_owner_arrival``; in any
        other, the owner's first arrival settles that none is ever written. An arrival of anyone else, and every
        later one of the owner's, writes nothing. A failed write is logged and never fails the arrival."""
        if not is_owner_participant(identity):
            return
        with self._onboarding_facts_lock:
            recorded = self.onboarding_facts.read()
            if recorded.owner_arrival != OwnerArrival.UNDECIDED:
                return
            is_logged = (self.state_directory / LOG_OWNER_ARRIVAL_FILENAME).exists()
            try:
                if is_logged:
                    self.activity.append_owner_arrived(str(client_id))
                self.onboarding_facts.write(
                    recorded.model_copy_update(
                        to_update(
                            recorded.field_ref().owner_arrival,
                            OwnerArrival.WRITTEN if is_logged else OwnerArrival.NEVER_WRITTEN,
                        )
                    )
                )
            except (OSError, ShellStateError) as e:
                logger.opt(exception=e).warning("Failed to record the owner's first arrival")

    def record_provider_activity(self, report: ProviderActivityReport) -> None:
        """Record what the chat app reported of the workspace's AI provider accounts in the client-activity log,
        naming the client only when the shell knows it; a failed append is logged and never fails the report."""
        client_id = self._logged_client_id(report.client_id)
        try:
            match report.kind:
                case ProviderActivityKind.PROVIDER_CONNECTED:
                    self.activity.append_provider_connected(
                        report.account_lane(),
                        report.is_new_account,
                        report.account_count,
                        report.account_seq,
                        report.credential_kind,
                    )
                case ProviderActivityKind.PROVIDER_DISCONNECTED:
                    self.activity.append_provider_disconnected(
                        report.account_lane(), report.account_count, report.account_seq, report.credential_kind
                    )
                case ProviderActivityKind.PROVIDER_STEP_SHOWN:
                    self.activity.append_provider_step_shown(client_id, report.account_count)
                case ProviderActivityKind.PROVIDER_STEP_DONE:
                    self.activity.append_provider_step_done(client_id, report.account_count)
                case _ as unreachable:
                    assert_never(unreachable)
        except OSError as e:
            logger.opt(exception=e).warning("Failed to record a {} report", report.kind)

    def record_first_chat_suggestion(self, report: FirstChatSuggestionReport) -> None:
        """Record what the chat app reported of a suggestion picked in the workspace's first conversation in the
        client-activity log, naming the client only when the shell knows it; a failed append is logged and never
        fails the report."""
        try:
            self.activity.append_first_chat_suggestion_clicked(
                self._logged_client_id(report.client_id), report.suggestion_id, report.is_owner
            )
        except OSError as e:
            logger.opt(exception=e).warning("Failed to record a first-chat suggestion report")

    def record_window_input(
        self,
        client_id: ClientId,
        reports: Sequence[WindowInputReport],
        now: datetime,
        heartbeat_input_at: datetime | None,
    ) -> None:
        """Record a heartbeat's input reports in the client-activity log as ``window_input`` events (the
        app-usage-signals spec, section 6.2). A window still on a desktop is recorded with that desktop's app and
        desktop, whatever the page said; one that is gone with the reported app, which must be registered, and the
        client's active desktop. Input reports go first, so a window reported with both kinds in one heartbeat is
        written as input. A heartbeat reporting no window reads nothing, and a desktops record the shell cannot bring
        up to date drops the reports with a warning, never the heartbeat.

        An input report, or a focus report that reached the window unprompted, also tells the shell the person has
        seen what a show put in that window before then (contracts.md section 4.4a): the report's own age dates it,
        else, for input from a page that sends none, the heartbeat's newest input (``heartbeat_input_at``)."""
        if not reports:
            return
        self._note_attended_windows(client_id, reports, now, heartbeat_input_at)
        try:
            desktops = self.list_desktops()
        except ShellStateError as e:
            logger.opt(exception=e).warning(
                "Dropped {} input reports of client {}: the desktops cannot be read", len(reports), client_id
            )
            return
        window_by_id = {window.id: (desktop, window) for desktop in desktops for window in desktop.windows}
        is_owner = self._is_owner_client(str(client_id))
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
                    is_owner=is_owner,
                    now=now,
                )
            except OSError as e:
                logger.opt(exception=e).warning("Failed to record input in window {} of {}", report.window_id, app)

    def _note_attended_windows(
        self,
        client_id: ClientId,
        reports: Sequence[WindowInputReport],
        now: datetime,
        heartbeat_input_at: datetime | None,
    ) -> None:
        """Clear the attention record of every window the person clicked or typed in, or that focus reached
        unprompted in a page that reports no input, after its show."""
        for report in reports:
            if report.kind is WindowInputKind.INPUT:
                # CLEANUP: drop the heartbeat_input_at fallback (and the parameter, here, in record_window_input and
                # in the server's heartbeat route) once a template release whose shell page sends each window's
                # input_age_seconds has shipped and no shell page loaded before it is still open.
                fallback_at = heartbeat_input_at
            elif report.is_reached:
                fallback_at = None
            else:
                continue
            attended_at = (
                now - timedelta(seconds=report.input_age_seconds)
                if report.input_age_seconds is not None
                else fallback_at
            )
            if attended_at is None:
                continue
            try:
                self.attention.note_attended(client_id, report.window_id, attended_at)
            except ShellStateError as e:
                logger.opt(exception=e).warning("Failed to clear the attention record of window {}", report.window_id)

    def _hold_for_attention(self, client_id: ClientId, window_id: WindowId) -> None:
        """Record that a show put something in the window for the person to see. The show is on screen already, so a
        failed write is logged and never fails it: a later show may then repoint the window."""
        try:
            self.attention.note_shown(client_id, window_id, datetime.now(timezone.utc), self._window_ids)
        except ShellStateError as e:
            logger.opt(exception=e).warning("Failed to record the show in window {} for attention", window_id)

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
                    self.close_window(desktop.id, window.id, None, None)
        self.lifecycle.stop_app(app)

    def close_window(
        self, desktop_id: str, window_id: WindowId, client_id: ClientId | None, requester: OpRequester | None
    ) -> bool:
        """Close a window for everyone: off the desktop and out of every client's layout of it, and its app told;
        False when the desktop did not hold it (idempotent). Raises PinnedWindowError (a 409) for a pinned window,
        which is never closed. The close is recorded in the client-activity log as a ``window_closed``, with
        ``client_id`` (the client that asked, None when no client did) and ``requester`` (an op's, None for a
        client's own)."""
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
        self._record_windows_closed(client_id, desktop.id, (closing,), requester)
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

    def _window_ids(self) -> set[WindowId]:
        """Every window of every desktop."""
        return {window.id for desktop in self.desktops.list_desktops() for window in desktop.windows}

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
        first remaining desktop. Raises LastDesktopError for the last one. Each window that goes with it is recorded
        in the client-activity log as a ``window_closed`` with no client."""
        outcome = self.desktops.delete_desktop(desktop_id)
        self.placements.delete_desktop_layouts(desktop_id)
        self.clients.drop_windows([window.id for window in outcome.deleted.windows])
        for client in self.clients.list_clients():
            if client.active_desktop == outcome.deleted.id:
                self.set_client_active_desktop(client.id, outcome.fallback_desktop_id)
        self.broadcast_desktops_updated()
        logger.info("Deleted desktop {} (fallback {})", desktop_id, outcome.fallback_desktop_id)
        self._record_windows_closed(None, outcome.deleted.id, outcome.deleted.windows, None)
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
        or is no longer theirs), while a returning client of theirs keeps the desktop it was on. None while the
        workspace has no desktop."""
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
            outcome = (
                self._land_visiting_user(user_id, identity, profile, record, desktops, now)
                if user_id is not None
                else ClientArrivalOutcome(desktop_id=shared_landing, created_desktop=None, replaced_desktop_name=None)
            )
            recorded = self.clients.record_arrival(
                client_id, user_id, participant_key_of(identity), outcome.desktop_id, now
            )
        self.lifecycle.mark_visited()
        self._record_owner_arrival(client_id, identity)
        self.record_onboarding_facts()
        if outcome.created_desktop is not None:
            self.broadcast_desktops_updated()
        # A client that already had a record may have other windows open on the desktop it was moved off.
        if record is not None and recorded.is_active_desktop_changed:
            self.broadcaster.broadcast_active_desktop_changed(
                str(client_id), str(outcome.desktop_id), recorded.record.desktop_revision, None
            )
        return outcome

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
        the first desktop (its wallpaper, and its windows as new windows), with the next free glyph and that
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
        created = self.desktops.add_desktop(seeded)
        logger.info(
            "Seeded desktop {!r} for user {} from {!r} ({} window(s))",
            created.name,
            identity.user_id,
            source.name,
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
def _launched_not_opened(
    entry: AppInventoryEntry, launch_path: RegistryLaunchPath, error: ShellStateError
) -> LaunchedNotOpenedError:
    """The refusal of a launch the app took when no window could be written to show it, a full disk named as such.
    It says what of the launch did happen only where the person sent something (a message, or text put into the
    app); any other launch it names by its label as not opened."""
    name = entry.display_name
    is_out_of_space = error.kind is RefusalKind.OUT_OF_SPACE
    why = (
        ", but this workspace is out of space, so its window couldn't be opened."
        if is_out_of_space
        else ", but its window couldn't be opened."
    )
    if launch_path.text_param is not None:
        message = f"Your message was sent to {name}{why}"
    elif launch_path.draft_param is not None:
        message = f"Your text was put into {name}{why}"
    elif is_out_of_space:
        message = f"Couldn't open \u201c{launch_path.label}\u201d, because this workspace is out of space."
    else:
        message = f"Couldn't open \u201c{launch_path.label}\u201d."
    return LaunchedNotOpenedError(
        f"{entry.row.name} took the launch, but its window could not be recorded: {error}",
        user_facing_message=message,
        kind=RefusalKind.LAUNCHED_NOT_OPENED_OUT_OF_SPACE if is_out_of_space else RefusalKind.LAUNCHED_NOT_OPENED,
    )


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


def _workspace_color_path(repo_root: Path) -> Path:
    """Where the shell keeps the workspace colour."""
    return _under_repo_root(Path(WORKSPACE_COLOR_STATE_PATH), repo_root)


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
        shortcuts=ShortcutStore(state_directory=state_directory),
        app_theming=app_theming,
        placements=PlacementStore(state_directory=state_directory),
        window_paths=WindowPathStore(state_directory=state_directory),
        attention=AttentionWindowStore(state_directory=state_directory),
        wallpaper_files_directory=_under_repo_root(wallpaper_files_directory, repo_root),
        clients=ClientStore(state_directory=state_directory),
        users=UserStore(state_directory=state_directory),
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
        avatar_catalog=AvatarCatalogStore(
            directory=_under_repo_root(avatar_catalog_directory, repo_root),
            workspace_color_path=_workspace_color_path(repo_root),
        ),
        avatar_selection=AvatarSelectionStore(state_directory=state_directory),
        tour=TourStore(state_directory=state_directory),
        onboarding_facts=OnboardingFactsStore(state_directory=state_directory),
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
    resolved_inventory.add_registry_change_listener(shell.record_onboarding_facts)
    return shell
