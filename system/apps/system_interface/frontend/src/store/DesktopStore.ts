/**
 * ``DesktopStore``: the one class with mutable fields (desktop-interface plan section 6.2). It
 * holds this client's state (the record the reducers step), the theme metrics and the backdrop
 * size the geometry needs, the gesture in progress, and whether the launcher is open; applies
 * the reducers; schedules redraws; saves the layout with a debounce, a save id, and the stamp it
 * was based on (a stale save is refused with 409 and the layout refetched); and subscribes to
 * the socket. Everything that reads or writes the shell goes through here, the phone layout's showing of one
 * window at a time included (plan-phone-interface.md): a phone never writes a placement, lands where it
 * left off, and opens every window on the first desktop, out of every other client's sight.
 */

import type {
  LaunchOutcome,
  LaunchRequest,
  LaunchTarget,
  PageShowOutcome,
  PageShowRequest,
  PlacementsSaveRequest,
  WindowOpenOutcome,
  WindowOpenRequest,
} from "../model/api";
import {
  OPEN_FILE_MESSAGE,
  OPEN_URL_MESSAGE,
  classifyLink,
  externalLinkMessageType,
  isCustomSchemeLink,
} from "@imbue/workspace-ui/src/links";
import { LaunchNotTakenError, StalePlacementsSaveError } from "../model/api";
import { failureSentence, fallbackSentence } from "@imbue/workspace-ui/src/models/failure";
import type { Failure, FailureMessage, RetryMeans } from "@imbue/workspace-ui/src/models/failure";
import {
  ASK_AGENT_TO_FIX_LABEL,
  ASKING_AN_AGENT_LABEL,
  DRAFT_ASK_LABEL,
  agentFixTask,
  assistRequest,
} from "@imbue/workspace-ui/src/app_contract";
import type { AskDelivery, AskOrigin } from "@imbue/workspace-ui/src/app_contract";
import type {
  PageFailureState,
  ReportedFailure,
  ShownFailure,
  StartOutcome,
} from "@imbue/workspace-ui/src/app_contract";
import type { FailureStateAttrs } from "@imbue/workspace-ui/src/components/FailureButtons";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import {
  FREE_SPACE_INSTRUCTION,
  appNotFoundSentence,
  STOPPED_ASK_LABEL,
  couldNotStartRequest,
  isRetryable,
  refusalKindOf,
  stoppedFixRequest,
  stoppedSentence,
  retryAdviceOf,
  retryAdviceSentence,
  tookLaunchLead,
} from "../model/failures";
import type { FailureNotice } from "../model/failures";
import { refreshShellKeybindings } from "../model/keybindings";
import {
  ASK_NOT_DRAFTED_REASON,
  NO_DRAFT_APP_REASON,
  NO_TEXT_APP_REASON,
  appAskLaunchOf,
  appAskParams,
  appChatLaunchOf,
  appChatParams,
  appShortcutsOf,
  draftRowsOf,
  freeTextParams,
  freeTextRowsOf,
  launchPathOf,
  launchRowKindOf,
  mentionParams,
  mentionRowsOf,
  textRowDisabledReason,
} from "../model/launch";
import type { OnboardingActivity } from "../model/onboardingActivity";
import type { AppLaunch } from "../model/launch";
import { applyPresence, getOwnIdentity, getOwnParticipant } from "../model/Presence";
import { applyRoster, getRoster } from "../model/Roster";
import { isClientOf, isOwnDesktop, ownDesktops, ownerEntryOf } from "../model/Ownership";
import { applyChatsActivity } from "../model/ChatsActivity";
import {
  isMentionOf,
  nextExpiryOf,
  raisesBubble,
  withBubble,
  withoutChat,
  withoutExpired,
  withoutSpeaker,
} from "../model/Bubbles";
import type { BubbleStack } from "../model/Bubbles";
import { labelForApp, pinPageOfLink, shareDomainOf, windowAtBackendUrl, windowAtLocalAppHost } from "../model/pageUrl";
import type {
  AppRecord,
  AvatarCatalog,
  AvatarDesign,
  BubbleWire,
  ClientArrival,
  ClientRecord,
  Desktop,
  DesktopShortcut,
  EntryMode,
  EntryPresentation,
  FloatingPosition,
  Frame,
  GridCell,
  IfPresent,
  Inventory,
  LaunchPath,
  Layout,
  MessageRelay,
  OwnerLayout,
  PersonShortcuts,
  Placement,
  PresentUser,
  RosterParticipant,
  ShortcutMode,
  ShortcutTarget,
  ShortcutsByPerson,
  Wallpaper,
  WindowRecord,
  WindowState,
} from "../model/records";
import { isSameCell, isSameWindowPaths, shortcutKey } from "../model/records";
import { ToastQueue, type HandOffOutcome, type ToastAction } from "@imbue/workspace-ui/src/models/toasts";
import type { ShellChromeAnchor } from "@imbue/workspace-ui/src/app_contract";
import { isSameBox } from "../model/tourPlacement";
import type { Box } from "../model/tourPlacement";
import { OwnIdMinter, PAGE_ID_PREFIX, REPORT_ID_PREFIX, SAVE_ID_PREFIX, mintHex } from "../model/ownIds";
import { isPreviewShell } from "../model/PreviewShell";
import { noticeFromWire } from "../model/UpdateNotice";
import { applyResourceGauge, viewFromWire as resourceGaugeFromWire } from "../model/resourceGauge";
import type { DeepLink } from "../model/deepLinks";
import {
  backdropFrameOf,
  contentFittedRect,
  fitFrameToBackdrop,
  fitStateFrame,
  frameForState,
  frameFromPixels,
  frameToPixels,
  movedRect,
  resizedRect,
  snapFrame,
  snapZoneForRelease,
  unsnapFrame,
} from "../geometry/frames";
import type { FitMetrics, PixelPoint, PixelRect, PixelSize, ResizeEdge, SnapZone } from "../geometry/frames";
import { letterboxFor } from "../geometry/letterbox";
import type { Letterbox } from "../geometry/letterbox";
import { defaultFloatingPosition, floatingEntryRect, floatingPositionFromPixels } from "../geometry/floating";
import {
  cellAtPoint,
  cellRect,
  gridDimensions,
  placeShortcuts,
  placedShortcutKey,
  withRoomMadeFor,
} from "../geometry/grid";
import {
  chromeOf,
  EMPTY_THEME_CATALOG,
  resolveDesktopTheme,
  type ThemeCatalog,
  type ThemeChrome,
  type ThemeRecord,
} from "../model/themes";
import type { GridDimensions, PlacedShortcut } from "../geometry/grid";
import { isPlacementShown, placementOf } from "../geometry/stack";
import {
  activeDesktop,
  activeFocusedWindowId,
  activePlacements,
  appByName,
  appsShowingMessage,
  avatarPinnedEntryOf,
  desktopById,
  detachedWindowsOf,
  draftTargetOf,
  effectiveWindow,
  effectiveWindowTitle,
  entryLook,
  findWindow,
  initialDesktopState,
  isAppStoppable,
  isChatOnScreen,
  isEmbedderMessageHandled,
  isLayoutDirty,
  openableApps,
  pinnedWindowOf,
  reduceDesktopState,
  shownHistoryEntry,
  windowSettingsOf,
  withDeclaredWindowsPlacedIn,
  withShownRecorded,
} from "../reducers/desktopState";
import type {
  DesktopEvent,
  DesktopState,
  DetachedWindowReport,
  PhoneSheet,
  PhoneShown,
} from "../reducers/desktopState";
import { focusTargetOf, isShownWindowGone, phoneLanding, shownWindowOf } from "../reducers/phone";
import {
  STILL_CONNECTING_NOTICE,
  cellForAddedShortcut,
  drawnShortcutsOf,
  findShortcut,
  isShortcutOf,
  nextDesktopName,
  resolveLaunchRun,
  shortcutHolderOf,
  shortcutsOfDesktop,
  shortcutsOfPerson,
  withPersonShortcuts,
} from "../reducers/shortcuts";
import type { UnavailableReason } from "../reducers/shortcuts";
import type { ThemeMetrics, RenderModes } from "../theme/metrics";
import { ReconnectBackoff } from "@imbue/workspace-ui/src/models/backoff";
import type {
  ActiveDesktopChangedEvent,
  ClientEntriesChangedEvent,
  DesktopSocket,
  LayoutOpEvent,
  PlacementsUpdatedEvent,
} from "./socket";

// A gesture's save lands shortly after it ends; the shell edits the saved layout for agent ops, and
// an op that follows a gesture has to see the gesture in the file.
const SAVE_DEBOUNCE_MS = 300;

/** How often a window viewing somebody else's desktop re-reads the owner's layout when no ``placements_updated``
 *  push has arrived (the multiplayer spec, section 8.3): the pushes are the live signal, this the backstop. */
const VIEWING_REFRESH_INTERVAL_MS = 10_000;

/** How long after the backdrop last changed size the desktop layout reports it: a window being resized changes
 *  size many times a second, and only where it settles matters to a window viewing this client's desktop. */
export const VIEWPORT_REPORT_DEBOUNCE_MS = 300;

/** Why a window switches desktops: the user chose one ("user"), the bootstrap lands it ("landing"), or it follows the
 *  client's stored desktop, pushed or re-read ("follow"). The first two move the client; a follow moves nothing. */
export type SwitchCause = "user" | "landing" | "follow";

// How long a solo shell whose first layout does not say its window is out waits for the desktop's word before
// writing the detach itself: the main window's shell writes it as the window leaves, and that save is on its
// way while the solo shell boots, so a first load that beats it is followed by the broadcast within this.
const SOLO_HEAL_GRACE_MS = 1000;
/** How long the launcher's field keeps asking for a launch no app has taken yet: a workspace that was just started
 *  draws its desktop before every app can take one. */
export const LAUNCHER_SEND_BUDGET_MS = 60_000;
/** The wait before the launcher's field asks again: this at first, doubled each time, up to the longest. */
const LAUNCHER_SEND_FIRST_WAIT_MS = 1_000;
const LAUNCHER_SEND_LONGEST_WAIT_MS = 5_000;

/** The app and launch path a launch named, as the window knew them when it asked. */
interface LaunchAsked {
  readonly app: AppRecord | undefined;
  readonly launchPath: LaunchPath | null;
}

/** What one ask of the shell's launch route came to: a window showing the page (with why the shell could not record
 *  where it is, when it could not), a failure of the ask, or a launch that stood down before the shell was asked
 *  (the user already told why, when there is a why). */
type LaunchAttempt =
  | {
      readonly kind: "launched";
      readonly windowId: string;
      readonly unsavedKind: LaunchOutcome["unsavedKind"];
      readonly asked: LaunchAsked;
    }
  | { readonly kind: "stood-down" }
  | { readonly kind: "failed"; readonly error: unknown; readonly asked: LaunchAsked };

/** The routes the store calls, injectable so the store is tested against a fake shell. */
export interface DesktopApi {
  /** The desktops, the apps, and the clients in one read (contracts.md section 5.5): what a page boots from. */
  fetchInventory(): Promise<Inventory>;
  /** Create a desktop named ``name``, owned by this client's participant; the shell picks the rest. */
  createDesktop(name: string): Promise<Desktop>;
  renameDesktop(desktopId: string, name: string): Promise<Desktop>;
  /** Put the participant's own desktops in this order (every one of theirs, once); answers every desktop. */
  reorderDesktops(desktopIds: readonly string[]): Promise<Desktop[]>;
  setDesktopWallpaper(desktopId: string, wallpaper: Wallpaper | null): Promise<Desktop>;
  setDesktopTheme(desktopId: string, theme: string | null): Promise<Desktop>;
  /** The workspace's themes and its default (workspace-themes plan section 5.2). */
  fetchThemes(): Promise<ThemeCatalog>;
  setDefaultTheme(theme: string | null): Promise<void>;
  /** Turn a themeable app's theming on or off (workspace-themes plan section 7.1). */
  setAppTheming(app: string, isOn: boolean): Promise<void>;
  deleteDesktop(desktopId: string): Promise<string>;
  /** Put a shortcut in the requester's own list, in place of the one of the same app and launch path if there is
   *  one. Each shortcut edit answers the person the shell edited and their list after it. */
  setOwnShortcut(shortcut: DesktopShortcut): Promise<PersonShortcuts>;
  moveOwnShortcut(app: string, launch: string, cell: GridCell): Promise<PersonShortcuts>;
  removeOwnShortcut(app: string, launch: string): Promise<PersonShortcuts>;
  openWindow(desktopId: string, request: WindowOpenRequest): Promise<WindowOpenOutcome>;
  /** Run a launch path (post-launch-paths plan section 5.3): the shell resolves the page and opens or navigates.
   *  Throws ``LaunchNotTakenError`` when the launch failed before any app took it. */
  launch(desktopId: string, request: LaunchRequest): Promise<LaunchOutcome>;
  /** The ``show`` op for this client (contracts.md section 5.3): the shell chooses the window. */
  showPage(clientId: string, request: PageShowRequest): Promise<PageShowOutcome>;
  closeWindow(desktopId: string, windowId: string, clientId: string): Promise<void>;
  reportWindowLocation(
    desktopId: string,
    windowId: string,
    clientId: string,
    path: string,
    title: string,
  ): Promise<WindowRecord>;
  fetchPlacements(desktopId: string, clientId: string): Promise<Layout>;
  /** The desktop as its owner last arranged it (the multiplayer spec, section 8.3), for a window viewing it, with
   *  the backdrop size their client arranged it in. */
  fetchOwnerPlacements(desktopId: string): Promise<OwnerLayout>;
  savePlacements(desktopId: string, request: PlacementsSaveRequest): Promise<string | null>;
  /** This page's arrival at the shell: where its client lands, with a desktop seeded for a visitor who has none. */
  arrive(): Promise<ClientArrival>;
  fetchClients(): Promise<ClientRecord[]>;
  /** Record what this client's phone layout shows: a window, or the home grid for null. */
  recordShown(clientId: string, windowId: string | null): Promise<ClientRecord>;
  /** Record the backdrop size this client's desktop layout draws its frames in (section 8.3). */
  reportViewport(clientId: string, viewport: PixelSize): Promise<ClientRecord>;
  quitApp(appName: string): Promise<void>;
  setEntryPresentation(clientId: string, app: string, presentation: EntryPresentation): Promise<ClientRecord>;
  fetchAvatars(): Promise<AvatarCatalog>;
  selectAvatar(design: string): Promise<void>;
  relayEmbedderMessage(
    type: string,
    clientId: string,
    payload: Readonly<Record<string, unknown>>,
    sender: string,
    isAppStartedFirst: boolean,
  ): Promise<MessageRelay>;
  reportOnboardingActivity(clientId: string, activity: OnboardingActivity): Promise<void>;
}

/** A message this page received, from the Imbue Studio chrome or from an app's frame: its type and its own fields. */
export type EmbedderMessage = { readonly type: string } & Readonly<Record<string, unknown>>;

/** The sender the relay names for a message the Imbue Studio chrome sent (contracts.md section 5.6). */
export const EMBEDDER_SENDER = "embedder";

/** What a link to another workspace's app gets, since only that workspace can open it. */
export const OTHER_WORKSPACE_LINK_NOTICE = "That link belongs to another workspace, so it cannot open here.";

/** What a page shown or a window opened on this client's desktop gets while the client has only pop-outs open. */
export const SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE =
  "It opened on your desktop. Reopen the main Imbue Studio window to see it.";

/** What the page says while nothing has answered its startup reads (which client it is, then the desktops and apps)
 *  and they are being tried again on a timer. */
export const BOOT_NOT_RESPONDING_SENTENCE = "The workspace is not responding right now. Trying again\u2026";

/** The first wait before the startup read is tried again after nothing answered it, and the longest it grows to. */
export const BOOT_RETRY_FIRST_MS = 2_000;
export const BOOT_RETRY_CAP_MS = 15_000;

/** How long the startup read goes unanswered before its notice offers "Report a bug": a wait with no end owes a way
 *  out. */
export const BOOT_REPORT_AFTER_MS = 60_000;

/** What a refused request did not do, as its sentence says: an open, or any other change. */
const NOTHING_OPENED = "nothing was opened";
const NOTHING_CHANGED = "nothing was changed";

/** The prefix of every message type a link becomes when it is relayed to an app: ``open:url`` for a local URL, and
 *  ``open:<scheme>`` (``open:web`` for a web link) for an external one; ``open:file`` is the one that is no link. */
const OPEN_MESSAGE_PREFIX = "open:";

/** Where a failure of a start a page asked for goes: to the page's answer, rather than to a toast. */
export type FailureReport = (notice: FailureNotice) => void;

/** What the shared in-page failure state asks its remedies through. */
export type FailureConnection = NonNullable<FailureStateAttrs["connection"]>;

/** Where "Ask an agent to fix this" on a failure asks: the chat about the app the failure is about (laid out beside
 *  its window when it is shown in one), the main chat for a failure of the shell's own, or nowhere where the ask would
 *  go through what failed or the surface recovers by itself. */
type AgentAsk = { readonly about: AppRecord; readonly windowId: string | null } | "shell" | "withheld";

/** What an agent's button asks for where that is not to find and fix a fault (free up space, start a stopped app). */
interface AgentTask {
  readonly label: string;
  /** The ask's text, as ``agentFixTask`` words it with the task's own instruction. */
  readonly request: string;
  /** ``main-chat`` for a task a new chat could not serve (a full disk); the chat about the app otherwise. */
  readonly delivery?: AskDelivery;
  /** Ahead of the notice's other buttons, which cannot help until the agent has (Try again on a full disk). */
  readonly isFirst?: boolean;
}

/** Whether a notice owes an agent beyond a failure that says it owes help, where it is asked, and what for. */
interface AgentOffer {
  readonly agent: AgentAsk;
  /** The refusal leaves the person unable to do what they meant to, so it owes help though its failure does not say
   *  so. */
  readonly isStuck?: boolean;
  /** The agent's button, in place of "Ask an agent to fix this". */
  readonly task?: AgentTask;
}

/** An ask one of the shell's own buttons sends: the task as ``agentFixTask`` words it, the app it is about (null for
 *  a failure of the shell's own), the window it was pressed in (null for a toast), and where it goes. */
interface ShellAsk {
  readonly task: string;
  readonly about: AppRecord | null;
  readonly windowId: string | null;
  readonly delivery: AskDelivery;
}

/** What a refusal of a request the desktop built from the apps it held is worded with: the app and the launch path
 *  as the desktop last knew them, and how to try the request again. */
interface AskedFor {
  /** The app the request named, as this window knew it when it asked. */
  readonly app?: AppRecord;
  readonly launchLabel?: string;
  readonly retry?: () => void;
  /** The request would have opened something, which a refusal says was not ("nothing was opened"). */
  readonly isOpen?: boolean;
  /** The shortcut the request ran, which a refusal for its gone app or launch path offers to remove. */
  readonly shortcut?: ShortcutTarget;
  /** The failure is the app's own (it answered with an error, or could not be quit), so an agent it owes is asked in
   *  the chat about the app rather than the main chat. */
  readonly isAboutApp?: boolean;
  /** The request sent text the surface that ran it still holds (the launcher's field): where no agent can be asked
   *  about its failure, the person is offered the app itself, to send the text there. */
  readonly isTextKept?: boolean;
  /** A refusal with its reason leaves the person unable to do what they meant to, so it owes an agent though the
   *  refusal does not say so. */
  readonly isStuck?: boolean;
  /** How the request is asked again where its notice offers no Try again: by the open dialog it came from, whose own
   *  button is right there (``dialog``), or not at all (``nothing``: an ask's failure offers no second ask); by doing
   *  it again otherwise. A sentence says "Try again." only in that last case. */
  readonly retriedBy?: "dialog" | "nothing";
}

/** How a launch's failure is told: what failed, as a sentence stem for ``failureSentence`` (by default that the app
 *  couldn't open what was asked), and where it goes (a toast unless ``report`` takes it). */
interface LaunchFailureCopy {
  readonly whatFailed?: string;
  readonly report?: FailureReport;
  /** The launch carries an ask the shell wrote, which a note about the launch must not call the person's message. */
  readonly isAsk?: boolean;
  /** The launcher's field still holds the text the launch sent, which is how it is sent again: its toast offers no
   *  Try again, and, where no agent can be asked, the app itself to send the text there. */
  readonly isTextKept?: boolean;
  /** What a toast's Try again runs, when it is more than the launch itself. */
  readonly retry?: () => void;
  /** Told when the app took the launch though its window could not be opened: what it sent did go. */
  readonly onTaken?: () => void;
  /** The shortcut that ran the launch, which a refusal for its gone app or launch path offers to remove. */
  readonly shortcut?: ShortcutTarget;
}

/** Whether ``failure`` refuses something this window held that has gone in the meantime (an app, a launch path, a
 *  window, a desktop), so the window reads the workspace again. */
function isReadAgainFirst(failure: Failure): boolean {
  const kind = refusalKindOf(failure);
  return (
    kind === "app_unavailable" || kind === "launch_path_gone" || kind === "window_gone" || kind === "desktop_gone"
  );
}

/** What a full disk offers about ``told``: an agent, in the main chat (a new chat needs disk), asked to free up
 *  space, ahead of a Try again that cannot help until it has. */
function freeSpaceTask(told: FailureMessage): AgentTask {
  return {
    label: "Ask an agent to free up space",
    request: agentFixTask({ whatFailed: told.message, details: told.details, instruction: FREE_SPACE_INSTRUCTION }),
    delivery: "main-chat",
    isFirst: true,
  };
}

/** Try again, where the request can be repeated as it was asked. */
function tryAgainOf(asked: AskedFor): ToastAction[] {
  return asked.retry === undefined ? [] : [{ label: "Try again", run: asked.retry }];
}

/** How a notice's sentence says the request is asked again: by the Try again it offers (``tryAgain``) or the dialog
 *  it came from ("button"), not at all ("none"), else by doing it again ("redo"), the only case it says "Try
 *  again." itself. */
function sentenceRetryOf(asked: AskedFor, tryAgain: readonly ToastAction[]): RetryMeans {
  if (tryAgain.length > 0 || asked.retriedBy === "dialog") return "button";
  return asked.retriedBy === "nothing" ? "none" : "redo";
}

/** ``told`` with the retry advice an app's refusal carries added, where the person retries by doing it again: beside
 *  a Try again, or where nothing can retry it, the app's sentence stands alone. */
function withRetryAdvice(told: FailureMessage, failure: Failure, retry: RetryMeans): FailureMessage {
  const advice = retryAdviceOf(failure);
  if (advice === null || retry !== "redo") return told;
  return { ...told, message: `${told.message} ${retryAdviceSentence(advice)}` };
}

/** What a refused request did not do, as its sentence says. */
function outcomeOf(asked: AskedFor): string {
  return asked.isOpen === true ? NOTHING_OPENED : NOTHING_CHANGED;
}

/** What failed when the workspace's themes could not be read, which the theme chooser says in place of them. */
const THEMES_NOT_LOADED = "The themes couldn't be loaded";

/** What a page's draft into the pinned window was for, which its failure names. */
export type DraftPurpose = "page-draft" | "avatar-request" | "theme-request";
/** Why a click on a person's tray entry went nowhere: no app takes a mention of them. */
export const NO_MENTION_APP_REASON = "No app in this workspace can open a chat with them";
/** Why a window's "Chat about this app" went nowhere: no app declares a launch path about an app. */
export const NO_APP_CHAT_REASON = "No app in this workspace can open a chat about an app";
/** Why a chat could not be shown: no app takes the message that shows one. */
export const NO_CHAT_APP_REASON = "No app in this workspace shows a chat";
/** What a change refused while this window views somebody else's desktop gets (the multiplayer spec, section 8.3). */
export const STOP_VIEWING_FIRST_NOTICE = "Stop viewing first";
/** What "Stop viewing" says when it could not ask the shell where to go; pressing it again asks again. */
export const STOP_VIEWING_UNANSWERED_NOTICE = "Couldn't leave this desktop: the workspace did not answer";
/** What "Stop viewing" says when the viewer has no desktop of their own to go to (the workspace owner after
 *  deleting all of theirs; a visitor is always seeded one). */
export const STOP_VIEWING_NOWHERE_NOTICE = "Couldn't leave this desktop: you have no desktop of your own to go to";
/** How long a tray entry wears its hop class: a little past style.css's 420ms ``tray-hop``, so the class outlives
 *  the animation. */
export const TRAY_HOP_MS = 450;
/** The message that shows a chat, as the Imbue Studio app's notifications send it (the chat app registers for it). */
export const FOCUS_CHAT_MESSAGE_TYPE = "minds:focus-chat";
/** The sender a message of the shell's own is relayed as (for the relay's logs). */
export const SHELL_SENDER = "system_interface";

/** What the live-page layer does for the store, registered by that layer (it sits above the store). */
export interface PageDriver {
  /** Reload one window's page. */
  reload(windowId: string): void;
  /** Reload every page of an app. */
  reloadApp(appName: string): void;
  /** Send every page of an app the theme it wears again (its theming was turned on or off). */
  resendTheme(appName: string): void;
  /** Tell every greeted page somebody changed a keybinding, so it re-fetches its resolved chords. */
  broadcastKeybindingsChanged(): void;
  /** Send the page ``shell:close-request`` (the Imbue Studio close chord). */
  requestClose(windowId: string): void;
  /** Whether the window's page declared it owns the close chord (``closeChord: true``). */
  ownsCloseChord(windowId: string): boolean;
  /** Send every page that has loaded its handshake again, for a change it carries. */
  greetAll(): void;
  /** The shell is showing a page by itself, in a window of one of ``apps``; ``shown`` settles with the windows that
   *  show it. */
  leaveKeyboardWhileShowing(apps: ReadonlySet<string>, shown: Promise<readonly string[]>): void;
}

/** What the shell asks the embedding chrome for when a window is pulled out (the pull-out-window spec). */
export interface PopOutRequest {
  readonly windowId: string;
  readonly title: string;
  /** The window's rendered size in CSS px. */
  readonly width: number;
  readonly height: number;
}

/** A title-bar drag announced to the chrome, which watches the cursor from there (the pull-out-window spec,
 *  section 5.1): the window's rendered size and where inside it the pointer holds it, so the desktop window the
 *  chrome opens once the cursor leaves its window is sized and held the same way. */
export interface WindowDragRequest extends PopOutRequest {
  readonly grabX: number;
  readonly grabY: number;
}

/** A step of a watched drag as the chrome reports it (``minds:tear-out``): the cursor left the chrome's window
 *  by the tear-out distance and a desktop window of the chrome's follows it, came back inside, or the button was
 *  released while out. */
export type TearOutPhase = "out" | "in" | "released";

/** The shell's side of the pull-out conversation with the embedding chrome, injectable so the store is tested
 *  against a recorder. Every call is a no-op without an embedder. */
export interface PopOutBridge {
  requestPopOut(request: PopOutRequest): void;
  beginWindowDrag(request: WindowDragRequest): void;
  endWindowDrag(windowId: string, isDetached: boolean, isCancelled: boolean): void;
  reportDetachedWindows(windows: readonly DetachedWindowReport[]): void;
}

const NULL_POP_OUT_BRIDGE: PopOutBridge = {
  requestPopOut: () => undefined,
  beginWindowDrag: () => undefined,
  endWindowDrag: () => undefined,
  reportDetachedWindows: () => undefined,
};

/** Where an external link no app of the workspace takes opens: through the Imbue Studio chrome
 *  (``minds:open-external``), or in the user's own browser when no chrome can, a custom-scheme link in the app of the
 *  user's system it belongs to. */
export interface OutsideLinkOpener {
  openInEmbedder(url: string): void;
  openInBrowser(url: string): void;
  /** Launch a custom-scheme link by navigating this page to it, which opens no window and leaves the page where it
   *  is: an Imbue Studio that does not take custom-scheme links shows a popup of one as an empty window. */
  launchInSystemApp(url: string): void;
}

/** Which external links the embedder opens outside the workspace for it (``minds:embedder-capabilities``): any, and
 *  custom-scheme ones among them. */
export interface OutsideLinkCapabilities {
  readonly opensExternalLinks: boolean;
  readonly opensCustomSchemeLinks: boolean;
}

const NO_OUTSIDE_LINK_CAPABILITIES: OutsideLinkCapabilities = {
  opensExternalLinks: false,
  opensCustomSchemeLinks: false,
};

const NULL_OUTSIDE_LINK_OPENER: OutsideLinkOpener = {
  openInEmbedder: () => undefined,
  openInBrowser: () => undefined,
  launchInSystemApp: () => undefined,
};

/** The shell's side of immersive mode (the Screen integration spec, section 5): the ask to the embedding chrome to
 *  take the whole app window with the keyboard locked, or to give it back. Every call is a no-op without an
 *  embedder; the store asks only once the chrome has said it can (``minds:embedder-capabilities``). */
export interface ImmersiveBridge {
  requestImmersive(windowId: string, isOn: boolean): void;
}

const NULL_IMMERSIVE_BRIDGE: ImmersiveBridge = {
  requestImmersive: () => undefined,
};

/** Immersive mode as the chrome last reported it (``minds:immersive-changed``) while it is on: the window that
 *  asked for it, when this shell did the asking, and whether the keyboard lock was obtained. */
export interface ImmersiveStatus {
  readonly windowId: string | null;
  readonly isKeyboardLocked: boolean;
}

/** What the chrome says of immersive mode after every change. */
export interface ImmersiveChange {
  readonly isOn: boolean;
  readonly isKeyboardLocked: boolean;
  /** Why a request could not be honoured, when it could not. */
  readonly error: string | null;
}

/** What the toast says when the chrome could not enter immersive mode. */
export const IMMERSIVE_REFUSED_NOTICE = "Immersive mode could not start";

// The layout verbs that edit a placement, which two shells never apply. A solo shell (the pull-out-window spec,
// section 7.5) is a view of one window, and the desktop's arrangement belongs to the client's main window; its
// two exceptions are its own window's detach (the first load's fallback, when no desktop shell wrote it) and
// reattach (the way back when no desktop shell can take it). The phone layout shows windows without placing them.
const PLACEMENT_EDIT_EVENTS: ReadonlySet<DesktopEvent["type"]> = new Set([
  "window_raised",
  "window_minimized",
  "window_restored",
  "window_state_set",
  "window_frame_set",
  "window_detached",
  "window_reattached",
]);

export interface StoreDependencies {
  readonly clientId: string;
  readonly api: DesktopApi;
  readonly socket: DesktopSocket;
  readonly metrics: ThemeMetrics;
  readonly modes: RenderModes;
  /** Schedule a redraw of the views after a state change. */
  readonly redraw: () => void;
  /** Reload the whole interface (the ``reload_system_interface`` op). */
  readonly reloadInterface: () => void;
  /** The pull-out conversation with the embedder; absent means no embedder. */
  readonly popOut?: PopOutBridge;
  /** Where external links open when no app takes them; absent opens none. */
  readonly outsideLinks?: OutsideLinkOpener;
  /** Open the bug report a failure's "Report a bug" asks for, with the failure attached (null: a page that sent
   *  none); absent opens none. */
  readonly reportBug?: (failure: ReportedFailure | null) => void;
  /** The immersive-mode conversation with the embedder; absent means no embedder. */
  readonly immersive?: ImmersiveBridge;
  /** The one window this shell shows edge to edge (a pulled-out window's own desktop window), else null. */
  readonly soloWindowId?: string | null;
  /** Whether the chrome reopened the solo window's desktop window (a session restore, a reopen of the app, a
   *  backend retry) rather than opening it for a tear-out just now; absent means a tear-out, as an older chrome
   *  says. */
  readonly isSoloReopened?: boolean;
}

/** A navigation this client asked for on its own page (the chooser's draft), which the live pages honour
 *  even where the page just reported leaving that very path. */
export interface OwnNavigation {
  readonly windowId: string;
  readonly path: string;
}

/** A window move in progress: the rendered rectangle it started from and where it is now. */
export interface MoveGesture {
  readonly kind: "move";
  readonly windowId: string;
  readonly startRect: PixelRect;
  readonly startPointer: PixelPoint;
  readonly currentRect: PixelRect;
  /** The snap zone the pointer is in right now, drawn as the preview; applied on release. */
  readonly zone: SnapZone | null;
  /** Whether a snapped or maximized window has been un-snapped by this drag. */
  readonly isUnsnapped: boolean;
  /** Whether the chrome watches this drag (``minds:window-drag-started`` went out): it opens a desktop window of
   *  its own once the cursor leaves its window, and hears when the gesture ends here. */
  readonly isWatched: boolean;
  /** Whether the chrome reported the cursor past its window by the tear-out distance: it is dragging a desktop
   *  window of its own under the cursor, and this one is hidden until the drag comes back inside or ends (the
   *  pull-out-window spec). */
  readonly isTearingOut: boolean;
}

export interface ResizeGesture {
  readonly kind: "resize";
  readonly windowId: string;
  readonly edge: ResizeEdge;
  readonly startRect: PixelRect;
  readonly currentRect: PixelRect;
}

export interface ShortcutGesture {
  readonly kind: "shortcut";
  readonly app: string;
  readonly launch: string;
  /** The cell it was lifted from: the box it is drawn in for the whole drag, which the lift translates
   *  rather than moves, so the icon stays exactly where it was grabbed under the hand. */
  readonly originCell: GridCell;
  /** How far the pointer has travelled since the press: what the lifted icon is translated by. */
  readonly lift: PixelPoint;
  /** The cell the pointer is over: where the icon would land, and what the shortcut in it steps aside from. */
  readonly targetCell: GridCell;
}

/** A floating entry being dragged: its box's top-left corner follows the pointer less the grab offset. */
export interface FloatingEntryGesture {
  readonly kind: "floating-entry";
  readonly app: string;
  readonly grabOffset: PixelPoint;
  readonly currentRect: PixelRect;
}

/** A shortcut and the cell it should take: what an optimistic write of a person's list names, one per shortcut. */
interface ShortcutCellUpdate {
  readonly app: string;
  readonly launch: string;
  readonly cell: GridCell;
}

export type ActiveGesture = MoveGesture | ResizeGesture | ShortcutGesture | FloatingEntryGesture;

/** A watched drag this shell ended on its own release, whose last word from the chrome may still be on its way. */
interface ReleasedWatchedDrag {
  readonly windowId: string;
  readonly isDetached: boolean;
  /** The window's placement as the drag began, which a late pull-out puts back before detaching it. */
  readonly placementAtStart: Placement;
}

type Listener = () => void;

/** The theme this client wears, and whether it is a choice the theme chooser shows without having saved it. */
export interface ShownTheme {
  readonly record: ThemeRecord;
  readonly isPreview: boolean;
}

type ShownThemeListener = (shown: ShownTheme) => void;

export class DesktopStore {
  private state: DesktopState;
  private metrics: ThemeMetrics;
  private backdrop: PixelSize = { width: 0, height: 0 };
  private gesture: ActiveGesture | null = null;
  /** What this shell draws a window whose app fits it to its page's height by: the size its page last said its
   *  content has, and how much taller than its content area its chrome is drawn. Never saved, so each window of the
   *  client, and a viewer of the desktop, draws the page at its own backdrop. */
  private readonly contentSizeByWindowId = new Map<string, PixelSize>();
  private readonly chromeHeightByWindowId = new Map<string, number>();
  /** The fitted windows whose height a person set: drawn at their frame's height until their page's content
   *  changes. */
  private readonly heightsSetByHand = new Set<string>();
  private releasedWatchedDrag: ReleasedWatchedDrag | null = null;
  private isLauncherOpenNow = false;
  private isLauncherSendingNow = false;
  // Set when the shell had to seed a fresh desktop for this user at arrival; the notice shows once.
  private replacedDesktop: ReplacedDesktop | null = null;
  /** A theme picked in the theme chooser and not yet saved: shown while that desktop is on screen. */
  private themePreview: { readonly desktopId: string; readonly choice: string | null } | null = null;
  /** The workspace's themes as the shell last answered or pushed them. */
  private themeCatalog: ThemeCatalog = EMPTY_THEME_CATALOG;
  private hasThemeCatalog = false;
  /** Until the first catalog arrives the client cannot know its theme, so a failed read is retried, further apart
   *  each time. */
  private readonly themeReadBackoff = new ReconnectBackoff();
  private themeReadRetryTimer: ReturnType<typeof setTimeout> | null = null;
  /** Why the catalog could not be read, while none has arrived: the theme chooser shows it in place of its themes. */
  private themeReadFailure: ShownFailure | null = null;
  private readonly shownThemeListeners = new Set<ShownThemeListener>();
  /** The shown theme the listeners last heard. */
  private lastShownTheme: ShownTheme | null = null;
  private readonly listeners = new Set<Listener>();
  private readonly saveIds = new OwnIdMinter(SAVE_ID_PREFIX);
  private readonly reportIds = new OwnIdMinter(REPORT_ID_PREFIX);
  private readonly pageId = `${PAGE_ID_PREFIX}${mintHex()}`;
  // The newest revision of the client's stored desktop this window has heard of, pushed or read: news of an older
  // one was overtaken by a later move on its way here.
  private desktopRevisionHeard = 0;
  private saveTimer: ReturnType<typeof setTimeout> | null = null;
  private saveInFlight: Promise<void> | null = null;
  // Bumped as the shell takes each of this window's layout saves: a layout read issued before the save's answer
  // may have been taken before the save, and must not put back the layout the save replaced.
  private layoutSavesAnswered = 0;
  private layoutFetchSequence = 0;
  private pageDriver: PageDriver | null = null;
  private hasSocketConnected = false;
  // The path each window's page reported last, so a report answered out of order is not applied.
  private readonly latestReportedPaths = new Map<string, string>();
  /** The one navigation this client asked for itself and has not yet followed (``navigateOwnWindow``). */
  private ownNavigation: OwnNavigation | null = null;
  // Bumped by every desktops record the shell hands over (the bootstrap's read, each broadcast, its answer to a
  // linked window's navigate this window landed), and not by a local edit: the live pages follow their windows'
  // stored paths after the shell speaks.
  private desktopsRevision = 0;
  // Bumped by every word the shell has on everybody's shortcuts (the inventory's read, each broadcast), and not by
  // a local edit or an edit's answer: a refused edit is undone only while the shell has said nothing since.
  private shortcutsRevision = 0;
  // Bumped by every layout the shell hands over: an independent window's stored path arrives with the layout.
  private layoutLoadsRevision = 0;
  // Bumped by every push of the workspace's selection and of this client's entries: a read issued before a
  // push answers older than the push, and must not overwrite it.
  private avatarSelectionPushes = 0;
  private entryPushes = 0;
  // Bumped by every pushed theme catalog, by this client's own change of the default, and by every read of the
  // catalog as the read starts: a read answers only if none of them came since.
  private themeCatalogChanges = 0;
  // Resolved by the first app list to land: the bootstrap's inventory read, or the socket's ``apps_updated`` when
  // the socket is quicker; a deep link's open or launch waits for it.
  private readonly appsLoaded: Promise<void>;
  private markAppsLoaded: () => void = () => undefined;
  private readonly popOut: PopOutBridge;
  private readonly outsideLinks: OutsideLinkOpener;
  private readonly reportBug: (failure: ReportedFailure | null) => void;
  private readonly immersiveBridge: ImmersiveBridge;
  private readonly soloWindowId: string | null;
  /** Whether the embedder can pull a window out; off until it says so (an older chrome, a plain browser). */
  private canPopOut = false;
  /** Which external links the embedder opens outside the workspace for it; none until it says so. */
  private outsideLinkCapabilities = NO_OUTSIDE_LINK_CAPABILITIES;
  /** Whether the embedder opens its settings for the files shared from the user's computer; off until it says so. */
  private opensLocalFiles = false;
  /** Whether the embedder opens its bug report (its ``opensHelp``); off until it says so. */
  private canReportBug = false;
  /** Whether the embedder opens its workspace settings when a page asks; off until it says so. */
  private opensWorkspaceSettings = false;
  /** Whether the embedder draws coach marks on its own controls when a page asks; off until it says so. */
  private showsCoachMarks = false;
  /** Whether the embedder said it relays no provider sign-in; off until it says so, and under one that relays. */
  private declinesProviderRelay = false;
  /** Whether the embedder says where its own controls are when asked; off until it says so. */
  private locatesChromeAnchors = false;
  /** Where the embedder last said each of its own controls is, in this page's viewport, or null for one it does not
   *  show; a control it has not said of has no entry. */
  private readonly chromeAnchorBoxes = new Map<ShellChromeAnchor, Box | null>();
  /** Whether the embedder said it held the microphone back from this frame and asks the user for it on a page's
   *  request; off until it says so, and under one that gave the frame the microphone. */
  private grantsMicrophoneOnRequest = false;
  /** Whether the embedder takes immersive-mode requests; off until it says so (an older chrome, a plain browser). */
  private canImmerse = false;
  /** Immersive mode while the chrome says it is on; never persisted (the integration spec, S4). */
  private immersive: ImmersiveStatus | null = null;
  /** The window whose immersive request is out and unanswered, so the answer can be credited to it. */
  private immersiveRequestWindowId: string | null = null;
  /** The detached set as last reported to the embedder, serialized, so a redraw reports nothing new. */
  private lastReportedDetached: string | null = null;
  /** Solo mode's first layout load is still owed: the one load that may re-detach the solo window. */
  private isSoloFirstLayoutPending: boolean;
  /** The grace a solo shell gives the desktop's detach save before writing the detach itself. */
  private soloHealTimer: ReturnType<typeof setTimeout> | null = null;
  /** A solo shell's reattach is on its way to the shell: the detached-set report waits for it to land, since
   *  the chrome closes this window on a report without its window, which would abort the save. */
  private isReportHeldForSave = false;
  /** A window an agent op showed this phone before the desktops update that brings it landed. */
  private pendingPhoneShowId: string | null = null;
  /** Whether the page was out of sight since the socket last connected: a reconnect then reloads the phone's page,
   *  whose own connection most likely went down with the shell's. */
  private isHiddenSinceConnect = false;
  /** Why nothing has answered the startup read of the desktops and apps, shown in the backdrop until a read does. */
  private bootFailure: Failure | null = null;
  /** Since when nothing has answered the startup read (null while something has, or nothing failed). */
  private bootUnansweredSince: number | null = null;
  /** Whether a startup read has answered and the window landed: until then a read nothing answered is tried again. */
  private isBooted = false;
  /** The startup read under way, which a retry or a reconnect joins rather than starting a second. */
  private bootRead: Promise<void> | null = null;
  /** The next try of a startup read nothing answered, and how long the one after it waits. */
  private bootRetryTimer: ReturnType<typeof setTimeout> | null = null;
  private bootRetryDelayMs = BOOT_RETRY_FIRST_MS;
  /** The deep link the page was opened with, honoured once a startup read answers. */
  private bootDeepLink: DeepLink | null = null;
  /** Where the shell said this client lands, once an arrival has been answered; a retried startup read arrives again
   *  only while none has. */
  private bootArrival: ClientArrival | null = null;
  /** The phone shows home only for want of anything to land on: there is no desktop yet. Never recorded as where this client was, and the next read that has a desktop lands it. */
  private isLandingProvisional = false;
  /** The inventory read in flight after the start, which a second ask joins. */
  private inventoryRefresh: Promise<void> | null = null;
  /** The notes a refusal leaves on screen (plan-phone-interface.md's toasts). */
  readonly toasts: ToastQueue;
  /** The requests of the agents asked from the shell's own buttons whose launch has not settled. */
  private readonly agentAsks = new Set<string>();
  /** The stopped apps' notes up, by toast id, with whether the app list has shown the app stopped since. */
  private readonly toastsUntilRunning = new Map<number, { readonly app: string; isSeenStopped: boolean }>();
  /** The speech bubbles up over the tray (the multiplayer spec, section 6.5), in arrival order. */
  private bubbles: BubbleStack = [];
  private bubbleTimer: ReturnType<typeof setTimeout> | null = null;
  /** The roster entries connected at the last push, so one that just became connected hops. */
  private connectedKeys: ReadonlySet<string> = new Set();
  /** The tray entries hopping now, and the one timer that ends the hop. */
  private hopping: ReadonlySet<string> = new Set();
  private hopTimer: ReturnType<typeof setTimeout> | null = null;
  /** Whether an Imbue Studio chrome frames this page and has said what it can do: the tray's share button is
   *  drawn only then, since it sends the chrome a message. */
  private isEmbedderPresent = false;
  /** The clients as last read: what each person is looking at (the multiplayer spec, section 6.3). */
  private clients: readonly ClientRecord[] = [];
  /** Where every client's stored desktop moved since the clients were read, by client id: the
   *  ``active_desktop_changed`` news is every client's, so the tray can ring the owner of a desktop someone else is
   *  viewing (the multiplayer spec, section 8.3). */
  private readonly clientDesktopsHeard = new Map<string, string>();
  /** Whether the overview is up over the backdrop (the multiplayer spec, section 8.2). */
  private isOverviewOpenNow = false;
  /** This client's layouts of the desktops the overview draws thumbnails of, read once each while it is open; a
   *  desktop whose read is on its way has no entry yet. Cleared with the overview, whichever way it closes, so
   *  the next open reads them again. */
  private readonly overviewLayouts = new Map<string, Layout>();
  private readonly overviewLayoutReads = new Set<string>();
  /** The desktop whose deletion the overview is confirming in place, or null. */
  private overviewDeletingId: string | null = null;
  /** The desktop whose name the overview is editing in place, or null. */
  private overviewRenamingId: string | null = null;
  /** While this window views a desktop that is not the viewer's own, the desktop it was on, to go back to; null
   *  when it came from nowhere of its own (section 8.3). */
  private returnDesktopId: string | null = null;
  /** The viewed desktop's fallback refresh, running only while viewing: the owner's saves push
   *  ``placements_updated``, so this covers a missed push alone. */
  private viewingRefreshTimer: ReturnType<typeof setInterval> | null = null;
  /** The backdrop size the viewed desktop's owner arranged it in, from the last owner-layout read; null while not
   *  viewing, or when their client never reported one (the layout is then drawn at this backdrop's size). */
  private viewedViewport: PixelSize | null = null;
  /** The backdrop size report (section 8.3): whether the arrival has settled (the record it writes to exists only
   *  then), the size last reported, and the debounce of the next report. */
  private isArrivalSettled = false;
  private lastReportedViewport: PixelSize | null = null;
  private viewportReportTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly deps: StoreDependencies) {
    this.state = initialDesktopState(deps.clientId, deps.modes);
    this.metrics = deps.metrics;
    this.popOut = deps.popOut ?? NULL_POP_OUT_BRIDGE;
    this.outsideLinks = deps.outsideLinks ?? NULL_OUTSIDE_LINK_OPENER;
    this.reportBug = deps.reportBug ?? (() => undefined);
    this.immersiveBridge = deps.immersive ?? NULL_IMMERSIVE_BRIDGE;
    this.soloWindowId = deps.soloWindowId ?? null;
    this.isSoloFirstLayoutPending = this.soloWindowId !== null;
    this.appsLoaded = new Promise((resolve) => {
      this.markAppsLoaded = resolve;
    });
    this.toasts = new ToastQueue(() => this.notifyListeners());
  }

  /** Tell the user about a refusal. */
  private toast(message: string): void {
    this.toasts.show(message);
  }

  /** ``told`` as a surface shows it: ``actions``, and what a failure that owes help gets (it says so itself, or
   *  ``offer`` says the refusal leaves the person stuck): an agent, asked where and for what ``offer`` says, or
   *  "Report a bug" where none can be asked. */
  private noticeOf(told: FailureMessage, actions: readonly ToastAction[], offer: AgentOffer): FailureNotice {
    const isHelpOwed = told.isHelpOwed || offer.isStuck === true;
    const agent = isHelpOwed ? this.agentActionOf(told, offer) : null;
    const withAgent =
      agent === null ? actions : offer.task?.isFirst === true ? [agent, ...actions] : [...actions, agent];
    return {
      message: told.message,
      details: told.details,
      isHelpOwed,
      isBugReportOffered: isHelpOwed && agent === null,
      actions: withAgent,
    };
  }

  /** A sentence of the desktop's own that owes no help, with ``actions``. */
  private plainNotice(message: string, actions: readonly ToastAction[] = []): FailureNotice {
    return { message, details: null, isHelpOwed: false, isBugReportOffered: false, actions };
  }

  /** The agent's button about ``told`` ("Ask an agent to fix this", or the task ``offer`` names), asked where
   *  ``offer`` says; null where it is withheld, where the ask would go through the very app the failure is about
   *  (Chat), or where no agent can be asked at all. */
  private agentActionOf(told: FailureMessage, offer: AgentOffer): ToastAction | null {
    const { agent, task } = offer;
    if (agent === "withheld") return null;
    const about = agent === "shell" ? null : agent.about;
    const isUnaskable =
      about === null ? freeTextRowsOf(openableApps(this.state)).length === 0 : this.isAskedThrough(about);
    if (isUnaskable) return null;
    return this.askAgentAction(task?.label ?? ASK_AGENT_TO_FIX_LABEL, {
      task: task?.request ?? agentFixTask({ whatFailed: told.message, details: told.details }),
      about,
      windowId: agent === "shell" ? null : agent.windowId,
      delivery: task?.delivery ?? "app-chat",
    });
  }

  /** Toast a page's failed start (no page draws one): lasting when there is more to it than the sentence (a launch's
   *  reason, help it owes), a plain note otherwise (no app takes text, a refusal). */
  showStartFailure(failure: FailureMessage): void {
    this.toastNotice(this.refusedStartNotice(failure, []), {
      isLasting: failure.details !== null || failure.isHelpOwed,
    });
  }

  /** Toast a page's ask that was refused. One that owes help stays, with "Draft it in a chat" (the same ask left
   *  unsent in a chat's message box) and "Report a bug" (no agent is offered again), and keeps what the agent was
   *  asked, the page's own failure in it, under its details, so a bug report files both. One that owes none (nothing
   *  answered: asking again is its remedy) is told as any failed start is. */
  showAskFailure(failure: FailureMessage, text: string, windowId: string | null): void {
    if (!failure.isHelpOwed) {
      this.showStartFailure(failure);
      return;
    }
    const asked = `What the agent was asked:\n${text}`;
    const details =
      failure.details === null || failure.details.trim() === "" ? asked : `${failure.details}\n\n${asked}`;
    const draft: ToastAction = {
      label: DRAFT_ASK_LABEL,
      run: () => void this.draftAskAndTell(this.askAgent(text, windowId, "draft")),
      keepsToast: true,
    };
    this.toastNotice(this.refusedStartNotice({ ...failure, details }, [draft]), { isLasting: true });
  }

  /** A refused start as its toast tells it. It is a start's own failure, so it offers no ask: "Report a bug" where it
   *  owes help, beside ``actions``. */
  private refusedStartNotice(failure: FailureMessage, actions: readonly ToastAction[]): FailureNotice {
    return {
      message: failure.message,
      details: failure.details,
      isHelpOwed: failure.isHelpOwed,
      isBugReportOffered: failure.isHelpOwed,
      actions,
    };
  }

  /** Toast a change the person asked for that failed, in ``noticeFor``'s words for ``whatFailed``: a toast that
   *  stays, with its details and remedies. ``retry`` is what its Try again runs, offered where the failure is one to
   *  try again; a dialog still open passes none, its own button being right there. ``isStuck`` as ``AskedFor``
   *  says. */
  toastChangeFailure(
    whatFailed: string,
    error: unknown,
    {
      retry,
      isStuck,
      isDialogOpen,
    }: { readonly retry?: () => void; readonly isStuck?: boolean; readonly isDialogOpen?: boolean } = {},
  ): void {
    this.toastFailure(whatFailed, error, {
      isLasting: true,
      retry,
      isStuck,
      retriedBy: isDialogOpen === true ? "dialog" : undefined,
    });
  }

  /**
   * Show ``notice`` in a toast. A call site whose retry is the control just pressed asks for a plain note, which
   * still holds the details behind "See details"; any other shows one that stays, with its details and buttons, and
   * so does any notice that owes help or carries a button, which a note that leaves on its own cannot hold. A
   * notice's agent is among its own buttons, since only the store knows where to ask, so the toasts are given no
   * agent to ask: one marked as owing help draws "Report a bug" wherever the embedder opens one when it is drawn
   * (``reportBugAction``), which is said only of a notice that offers a bug report.
   */
  private toastNotice(notice: FailureNotice, { isLasting }: { readonly isLasting: boolean }): void {
    if (!isLasting && !notice.isHelpOwed && notice.actions.length === 0) {
      this.toasts.show(notice.message, { isLasting: false, details: notice.details });
      return;
    }
    const shownId = this.toasts.show(notice.message, {
      isLasting: true,
      details: notice.details,
      actions: notice.actions,
      isHelpOwed: notice.isBugReportOffered,
      isAgentWithheld: true,
    });
    if (notice.untilRunning !== undefined) {
      const app = appByName(this.state, notice.untilRunning);
      this.toastsUntilRunning.set(shownId, { app: notice.untilRunning, isSeenStopped: app?.is_running === false });
    }
  }

  /** Take down each stopped app's note once its app runs again. The app list may still say an app runs when its
   *  launch found it stopped, so only a reading of it running after one of it stopped counts. */
  private dismissNotesOfRunningApps(): void {
    const current = new Set(this.toasts.current().map((toast) => toast.id));
    for (const [id, watch] of this.toastsUntilRunning) {
      const app = appByName(this.state, watch.app);
      if (!current.has(id) || app === undefined) {
        this.toastsUntilRunning.delete(id);
      } else if (!app.is_running) {
        watch.isSeenStopped = true;
      } else if (watch.isSeenStopped) {
        this.toastsUntilRunning.delete(id);
        this.toasts.dismiss(id);
      }
    }
  }

  /** What users call the app, or "This app" for one this window no longer knows. */
  private displayNameOf(appName: string): string {
    return appByName(this.state, appName)?.display_name ?? "This app";
  }

  /**
   * The notice for ``error``, a failure of a request this window built from the apps and desktops it held, in
   * ``failureSentence``'s words for ``whatFailed``. A refusal for an app, a launch path, a window, or a desktop that
   * went in the meantime names them as this window last knew them and has this window read the workspace again. An
   * agent it owes is asked about the app when the failure is the app's (``asked.isAboutApp``), else in the main chat.
   */
  private noticeFor(whatFailed: string, error: unknown, asked: AskedFor = {}, isReadAgain = false): FailureNotice {
    const failure = describeRequestFailure(error);
    if (!isReadAgain && isReadAgainFirst(failure)) void this.refreshInventory();
    const tryAgain = tryAgainOf(asked);
    const app = asked.app;
    const shownTryAgain = isRetryable(failure) ? tryAgain : [];
    const retry = sentenceRetryOf(asked, shownTryAgain);
    const told = withRetryAdvice(failureSentence(failure, whatFailed, { retry }), failure, retry);
    const aboutApp: AgentAsk = app === undefined ? "shell" : { about: app, windowId: null };
    const outcome = outcomeOf(asked);
    switch (refusalKindOf(failure)) {
      case "app_unavailable":
        return this.noticeOf(
          {
            message: appNotFoundSentence(app?.display_name ?? "This app", outcome),
            details: failure.details,
            isHelpOwed: false,
          },
          this.shortcutRemoval(asked.shortcut),
          { agent: aboutApp, isStuck: true },
        );
      case "launch_path_gone":
        return this.noticeOf(
          {
            message:
              app === undefined || asked.launchLabel === undefined
                ? told.message
                : `${app.display_name} no longer offers “${asked.launchLabel}”, so ${outcome}.`,
            details: failure.details,
            isHelpOwed: false,
          },
          this.shortcutRemoval(asked.shortcut),
          { agent: aboutApp, isStuck: true },
        );
      case "window_gone":
        break;
      case "desktop_gone":
        return this.desktopGoneNotice(failure.details, null, outcome, tryAgain);
      case "out_of_space":
        return this.noticeOf(told, tryAgain, { agent: "shell", task: freeSpaceTask(told) });
      case "not_saved":
        // The shell's sentence says only that a change was not saved; what failed names which one.
        return this.noticeOf({ ...told, message: `${whatFailed}.` }, tryAgain, { agent: "shell" });
      case "app_stopped":
        if (app === undefined) break;
        return { ...this.stoppedNotice(app), details: failure.details, untilRunning: app.name };
      case "app_could_not_start":
        if (app === undefined) break;
        return this.couldNotStartNotice(app, `${app.display_name} couldn't start.`, failure.details, tryAgain);
      case "app_start_budget_spent":
        if (app === undefined) break;
        return this.couldNotStartNotice(app, told.message, failure.details, []);
      case "app_still_starting":
        // The shell's sentence ends by saying to try again in a moment, which a Try again beside it says itself.
        return this.noticeOf(
          app === undefined || tryAgain.length === 0
            ? told
            : { ...told, message: `${app.display_name} is still starting.` },
          tryAgain,
          { agent: "withheld" },
        );
      case "launched_not_opened_out_of_space":
        return this.noticeOf(told, [], { agent: "shell", task: freeSpaceTask(told) });
      case "launched_not_opened":
        return this.noticeOf(told, [], { agent: "shell" });
      case null:
        break;
    }
    const agent: AgentAsk = asked.isAboutApp === true ? aboutApp : "shell";
    const notice = this.noticeOf(told, shownTryAgain, { agent, isStuck: asked.isStuck });
    if (asked.isTextKept !== true || app === undefined || !notice.isBugReportOffered) return notice;
    return { ...notice, actions: [...notice.actions, this.openAppAction(app)] };
  }

  /** Tell ``tell`` (a toast, or the surface that ran the request) that a request this window built failed, in
   *  ``noticeFor``'s words. A refusal for something gone in the meantime first reads the workspace again, so the note
   *  offers what is still so after it: "Remove shortcut" only while the desktop still shows the shortcut (the shell
   *  drops a gone app's shortcuts itself), and the desktop the window was moved to off a deleted one. */
  private async tellFailure(whatFailed: string, error: unknown, asked: AskedFor, tell: FailureReport): Promise<void> {
    const failure = describeRequestFailure(error);
    if (!isReadAgainFirst(failure)) {
      tell(this.noticeFor(whatFailed, error, asked));
      return;
    }
    const before = this.state.activeDesktopId;
    await this.refreshInventory();
    if (refusalKindOf(failure) !== "desktop_gone") {
      tell(this.noticeFor(whatFailed, error, asked, true));
      return;
    }
    const now = activeDesktop(this.state);
    const name = now === null || now.id === before ? null : now.name;
    tell(this.desktopGoneNotice(failure.details, name, outcomeOf(asked), tryAgainOf(asked)));
  }

  /** What a request on a desktop another window deleted gets: what happened, and the desktop this window is on now
   *  (``desktopName``, null while it is not known), with Try again, which acts there. A stale view the window
   *  recovers from itself, so it offers no agent. */
  private desktopGoneNotice(
    details: string | null,
    desktopName: string | null,
    outcome: string,
    tryAgain: readonly ToastAction[],
  ): FailureNotice {
    const message =
      desktopName === null
        ? `The desktop you were on was deleted in another window, so ${outcome}.`
        : `The desktop you were on was deleted in another window, so ${outcome}. You're now on “${desktopName}”.`;
    return this.noticeOf({ message, details, isHelpOwed: false }, tryAgain, { agent: "withheld" });
  }

  /** "Remove shortcut" for the shortcut a request ran, while the active desktop still shows it; nothing otherwise. */
  private shortcutRemoval(shortcut: ShortcutTarget | undefined): ToastAction[] {
    const desktop = activeDesktop(this.state);
    if (shortcut === undefined || desktop === null) return [];
    if (findShortcut(this.state, desktop, shortcut.app, shortcut.launch) === undefined) return [];
    return [{ label: "Remove shortcut", run: () => void this.removeShortcut(shortcut.app, shortcut.launch) }];
  }

  /** "Open <App>": a plain open of the app's first page, which does not run the launch that took effect again. */
  private openAppAction(app: AppRecord): ToastAction {
    return { label: `Open ${app.display_name}`, run: () => void this.openWindowAt(app.name, "/", "focus") };
  }

  /** An "Ask an agent to ..." button: it reads "Asking an agent…" and takes no press while its ask is out, and its
   *  toast stays up until the ask is delivered. */
  private askAgentAction(label: string, ask: ShellAsk): ToastAction {
    return {
      label,
      run: () => this.askOnce(ask),
      keepsToast: true,
      pending: { isPending: () => this.isAskingAgent(ask.task), label: ASKING_AN_AGENT_LABEL },
    };
  }

  /** Whether an agent was asked ``request`` and its chat's window is not on the desktop yet. */
  isAskingAgent(request: string): boolean {
    return this.agentAsks.has(request);
  }

  /** Ask an agent ``request`` from a button of the shell's own that is about no app (an update left unfinished):
   *  in the main chat, as ``askAgent`` sends an ask with no window. */
  async askAgentFromShell(request: string): Promise<void> {
    await this.askOnce({ task: request, about: null, windowId: null, delivery: "app-chat" });
  }

  /** Send ``ask`` from one of the shell's own buttons, once at a time per task, answering whether it was delivered (its
   *  chat opened); a failure is toasted here, since ``askAgentAbout`` leaves that to its caller. */
  private async askOnce(ask: ShellAsk): Promise<HandOffOutcome> {
    if (this.agentAsks.has(ask.task) || this.refuseWhileViewing("ask an agent")) return "not-delivered";
    this.agentAsks.add(ask.task);
    this.notifyListeners();
    try {
      const outcome = await this.askAgentAbout(ask.task, ask.about, ask.windowId, ask.delivery);
      if (!outcome.isOpened) {
        const draft: ToastAction = { label: DRAFT_ASK_LABEL, run: () => this.draftAsk(ask), keepsToast: true };
        const actions = outcome.failure.isHelpOwed ? [draft] : [];
        this.toastNotice(this.refusedStartNotice(outcome.failure, actions), { isLasting: true });
      }
      return outcome.isOpened ? "delivered" : "not-delivered";
    } finally {
      this.agentAsks.delete(ask.task);
      this.notifyListeners();
    }
  }

  /** Leave ``ask`` unsent in a chat's message box, for the person to send. A draft that could not be made is told by
   *  ``draftText`` itself. */
  private draftAsk(ask: ShellAsk): void {
    if (this.refuseWhileViewing("ask an agent")) return;
    void this.draftAskAndTell(this.askAgentAbout(ask.task, ask.about, ask.windowId, "draft"));
  }

  /** A "Draft it in a chat" press: the draft ask, whose failure it answers rather than toasts, toasted here. */
  private async draftAskAndTell(drafting: Promise<StartOutcome>): Promise<void> {
    const outcome = await drafting;
    if (!outcome.isOpened) this.showStartFailure(outcome.failure);
  }

  /** An app that could not start, as its could-not-start page says it: ``sentence``, then ``actions`` and an agent
   *  asked to look at it, unless the app is the one agents are asked through, which can only be reported. */
  private couldNotStartNotice(
    app: AppRecord,
    sentence: string,
    details: string | null,
    actions: readonly ToastAction[],
  ): FailureNotice {
    return this.noticeOf({ message: sentence, details, isHelpOwed: true }, actions, {
      agent: { about: app, windowId: null },
      task: { label: "Ask an agent to look at it", request: couldNotStartRequest(app) },
    });
  }

  /** Tell the user, in a toast, that what they asked for failed with ``error`` (see ``tellFailure`` and
   *  ``toastNotice``). */
  private toastFailure(whatFailed: string, error: unknown, options: AskedFor & { readonly isLasting: boolean }): void {
    void this.tellFailure(whatFailed, error, options, (notice) => this.toastNotice(notice, options));
  }

  /** Whether a startup read has answered and the window landed: until then the desktop shows a spinner (or why the
   *  read has not answered), whatever the socket has brought meanwhile. */
  hasBootAnswered(): boolean {
    return this.isBooted;
  }

  /** Why the startup read of the desktops and apps has not answered, while no read has and nothing answered it: it
   *  is being tried again, and owes help (a way out, "Report a bug") once that has gone on for a while; null before
   *  the first answer and once a read has answered. */
  getBootFailure(): ShownFailure | null {
    const failure = this.bootFailure;
    if (failure === null) return null;
    const isLong = this.bootUnansweredSince !== null && Date.now() - this.bootUnansweredSince >= BOOT_REPORT_AFTER_MS;
    return { message: BOOT_NOT_RESPONDING_SENTENCE, details: failure.details, isHelpOwed: isLong };
  }

  /** Whether this window is viewing somebody else's desktop, in which case the change named by ``action`` is
   *  refused (the multiplayer spec, section 8.3: a viewed desktop is looked at, never arranged) and the user told
   *  once per gesture: a note already up covers the rest of the gesture (a restore that raises, a close that
   *  minimizes), so the refusals of one press raise one note. */
  private refuseWhileViewing(action: string): boolean {
    if (this.viewedDesktop() === null) return false;
    console.info(`[si] refused to ${action} while viewing somebody else's desktop`);
    if (!this.toasts.current().some((toast) => toast.message === STOP_VIEWING_FIRST_NOTICE)) {
      this.toast(STOP_VIEWING_FIRST_NOTICE);
    }
    return true;
  }

  /** The one window this shell shows alone, or null for the whole desktop. */
  getSoloWindowId(): string | null {
    return this.soloWindowId;
  }

  /** Whether the embedder can pull a window out into a desktop window of its own. */
  getCanPopOut(): boolean {
    return this.canPopOut;
  }

  /** The embedder said what it can do (``minds:embedder-capabilities``). */
  setCanPopOut(canPopOut: boolean): void {
    if (this.canPopOut === canPopOut) return;
    this.canPopOut = canPopOut;
    this.notifyListeners();
  }

  /** The embedder said which external links it opens for the workspace (``minds:embedder-capabilities``). */
  setOutsideLinkCapabilities(capabilities: OutsideLinkCapabilities): void {
    this.outsideLinkCapabilities = capabilities;
  }

  /** Whether the embedder opens its settings for the files shared from the user's computer, which each page is told
   *  in its handshake. */
  getOpensLocalFiles(): boolean {
    return this.opensLocalFiles;
  }

  /** The embedder said whether it opens its settings for shared files (``minds:embedder-capabilities``). Pages
   *  already greeted hear it as the shell's rebroadcast of that message. */
  setOpensLocalFiles(opensLocalFiles: boolean): void {
    this.opensLocalFiles = opensLocalFiles;
  }

  /** Whether "Report a bug" can work: the embedder opens its bug report. The pages learn it from their handshake. */
  getCanReportBug(): boolean {
    return this.canReportBug;
  }

  /** The embedder said whether it opens its bug report (``opensHelp`` in ``minds:embedder-capabilities``). It says
   *  so once, after the pages may have loaded, so a change is handed to every page in a fresh handshake. */
  setCanReportBug(canReportBug: boolean): void {
    if (this.canReportBug === canReportBug) return;
    this.canReportBug = canReportBug;
    this.pageDriver?.greetAll();
    // The toasts already up decide their "Report a bug" as they draw.
    this.notifyListeners();
  }

  /** What a toast's "Report a bug" runs: the bug report about its failure, or null while the embedder
   *  opens none. */
  reportBugAction(): ((failure: ReportedFailure) => void) | null {
    return this.canReportBug ? (failure) => this.reportBug(failure) : null;
  }

  /** Whether a failure ``app`` caused is Imbue's to hear about: the app is built in (``system = true`` in its
   *  app.toml). A user's own app's faults are not Imbue's bugs, so neither its pages nor the shell's toasts about its
   *  failures offer "Report a bug". */
  isBuiltInApp(app: string): boolean {
    return appByName(this.state, app)?.system === true;
  }

  /** Whether a page of ``app`` may offer "Report a bug", which its handshake says: the embedder opens a bug report
   *  and the app is built in. */
  canReportBugFor(app: string): boolean {
    return this.canReportBug && this.isBuiltInApp(app);
  }

  /** A page of ``app`` sent ``shell:report-bug``: the bug report about ``failure`` opens where that page may offer
   *  one (``canReportBugFor``); null opens it with nothing attached. */
  reportBugFromPage(app: string, failure: ReportedFailure | null): void {
    if (this.canReportBugFor(app)) this.reportBug(failure);
  }

  /** Whether the embedder opens its workspace settings when a page asks, which each page is told in its handshake. */
  getOpensWorkspaceSettings(): boolean {
    return this.opensWorkspaceSettings;
  }

  /** The embedder said whether it opens its workspace settings (``minds:embedder-capabilities``). Pages already
   *  greeted hear it as the shell's rebroadcast of that message. */
  setOpensWorkspaceSettings(opensWorkspaceSettings: boolean): void {
    this.opensWorkspaceSettings = opensWorkspaceSettings;
  }

  /** Whether the embedder draws coach marks on its own controls when a page asks, which each page is told in its
   *  handshake. */
  getShowsCoachMarks(): boolean {
    return this.showsCoachMarks;
  }

  /** The embedder said whether it draws coach marks (``minds:embedder-capabilities``). Pages already greeted hear it
   *  as the shell's rebroadcast of that message. */
  setShowsCoachMarks(showsCoachMarks: boolean): void {
    this.showsCoachMarks = showsCoachMarks;
  }

  /** Whether the embedder said it relays no provider sign-in, which each page is told in its handshake. */
  getDeclinesProviderRelay(): boolean {
    return this.declinesProviderRelay;
  }

  /** The embedder said whether it relays provider sign-ins (``minds:embedder-capabilities``). Pages already greeted
   *  hear it as the shell's rebroadcast of that message. */
  setDeclinesProviderRelay(declinesProviderRelay: boolean): void {
    this.declinesProviderRelay = declinesProviderRelay;
  }

  /** Whether the embedder says where its own controls are when asked (``minds:locate-chrome-anchor``). */
  getLocatesChromeAnchors(): boolean {
    return this.locatesChromeAnchors;
  }

  /** The embedder said whether it says where its own controls are (``minds:embedder-capabilities``). */
  setLocatesChromeAnchors(locatesChromeAnchors: boolean): void {
    this.locatesChromeAnchors = locatesChromeAnchors;
  }

  /** Where the embedder last said its control ``anchor`` is, in this page's viewport: null when it shows none, and
   *  undefined before it has said. */
  getChromeAnchorBox(anchor: ShellChromeAnchor): Box | null | undefined {
    return this.chromeAnchorBoxes.get(anchor);
  }

  /** The embedder said where its control ``anchor`` is (``minds:chrome-anchor-box``). Only a change redraws: the
   *  tour asks again on every follow tick. */
  noteChromeAnchorBox(anchor: ShellChromeAnchor, box: Box | null): void {
    const known = this.chromeAnchorBoxes.get(anchor);
    if (known !== undefined && isSameBox(known, box)) return;
    this.chromeAnchorBoxes.set(anchor, box);
    this.deps.redraw();
  }

  /** Whether the embedder said it grants the microphone on request, which each page is told in its handshake. */
  getGrantsMicrophoneOnRequest(): boolean {
    return this.grantsMicrophoneOnRequest;
  }

  /** The embedder said whether it held the microphone back from this frame (``minds:embedder-capabilities``). It says
   *  so after the pages may have loaded, so a change is handed to every page in a fresh handshake. */
  setGrantsMicrophoneOnRequest(grantsMicrophoneOnRequest: boolean): void {
    if (this.grantsMicrophoneOnRequest === grantsMicrophoneOnRequest) return;
    this.grantsMicrophoneOnRequest = grantsMicrophoneOnRequest;
    this.pageDriver?.greetAll();
  }

  /** Whether the embedder can take the app window immersive for a window of this desktop. */
  getCanImmerse(): boolean {
    return this.canImmerse;
  }

  /** The embedder said whether it takes immersive-mode requests (``minds:embedder-capabilities``). */
  setCanImmerse(canImmerse: boolean): void {
    if (this.canImmerse === canImmerse) return;
    this.canImmerse = canImmerse;
    this.notifyListeners();
  }

  /** Immersive mode as the chrome last reported it, or null while it is off. */
  getImmersive(): ImmersiveStatus | null {
    return this.immersive;
  }

  /** Ask the chrome to take the app window immersive for ``windowId`` (the fullscreen strip's or the window menu's
   *  "Immersive"). Called straight from the click handler: the chrome needs the gesture's activation for its
   *  fullscreen request, so nothing may wait between the click and the send. Nothing is asked of a chrome that
   *  never said it could. */
  requestImmersive(windowId: string): void {
    if (!this.canImmerse || findWindow(this.state, windowId) === null) return;
    this.immersiveRequestWindowId = windowId;
    this.immersiveBridge.requestImmersive(windowId, true);
  }

  /** Ask the chrome to leave immersive mode (the strip's control, the menu's row); the mode ends when the chrome
   *  says so. The ask names the window that entered it, else ``windowId``, the one the control belongs to: the
   *  contract validates the id, so a mode the chrome entered on its own still needs a real one to leave by. */
  leaveImmersive(windowId: string): void {
    const immersive = this.immersive;
    if (immersive === null) return;
    this.immersiveBridge.requestImmersive(immersive.windowId ?? this.immersiveRequestWindowId ?? windowId, false);
  }

  /** The chrome said immersive mode changed (``minds:immersive-changed``), by a request of this shell's or on its
   *  own (the user held Escape, the OS left fullscreen). A refused request is a toast. */
  onImmersiveChanged(change: ImmersiveChange): void {
    if (change.error !== null) this.toast(`${IMMERSIVE_REFUSED_NOTICE}: ${change.error}`);
    this.immersive = change.isOn
      ? { windowId: this.immersiveRequestWindowId, isKeyboardLocked: change.isKeyboardLocked }
      : null;
    if (!change.isOn) this.immersiveRequestWindowId = null;
    this.notifyListeners();
  }

  /** Whether a window move in progress has pulled ``windowId`` out of the chrome's window (it is hidden meanwhile). */
  isTearingOut(windowId: string): boolean {
    return this.moveGestureOf(windowId)?.isTearingOut === true;
  }

  private moveGestureOf(windowId: string): MoveGesture | null {
    const gesture = this.gesture;
    return gesture !== null && gesture.kind === "move" && gesture.windowId === windowId ? gesture : null;
  }

  /** The chrome reported a step of the drag it watches. "out": the window is detached where it stood, its
   *  frame untouched, and saved at once, so the chrome's own desktop window (which stands in for it under the
   *  cursor from here) reads a placement that already says so, in this shell's stacking order. "in": the chrome
   *  dropped that window, and this one is brought back and shown again where the drag has it, saved at once
   *  too. "released": the button came up while out, and the gesture is over; the placement is already what it
   *  is to be, so nothing is written. This shell is the one writer during a drag; the chrome's window only
   *  reads. A word on a watched drag this shell already ended on its own release still stands
   *  (``takeLateTearOut``). */
  setTearOut(windowId: string, phase: TearOutPhase): void {
    const gesture = this.moveGestureOf(windowId);
    if (gesture === null) {
      this.takeLateTearOut(windowId, phase);
      return;
    }
    if (!gesture.isWatched) return;
    if (phase === "released") {
      if (!gesture.isTearingOut) return;
      this.gesture = null;
      this.notifyListeners();
      return;
    }
    const isTearingOut = phase === "out";
    if (gesture.isTearingOut === isTearingOut) return;
    this.gesture = { ...gesture, isTearingOut, zone: isTearingOut ? null : gesture.zone };
    if (isTearingOut) this.detachDraggedWindow(windowId);
    else this.bringBackDraggedWindow(windowId);
    this.notifyListeners();
  }

  /** Out: the window is detached where it stood, its frame untouched, so a return lands where the drag began.
   *  Saved at once, since the chrome's window reads the placement as soon as it loads. */
  private detachDraggedWindow(windowId: string): void {
    this.dispatch({ type: "window_detached", windowId });
    void this.flushPendingSave();
  }

  /** The chrome's word on a watched drag this shell already ended on its own release, which reached it first. The
   *  chrome's word stands: "released" after a release inside means the chrome kept the window it pulled out, so
   *  this one goes out too, from the placement the drag began at, as if "out" had come in time; "in" after a
   *  release outside means the chrome dropped its window, so this one comes back. A late "out" alone changes
   *  nothing: the chrome follows it with "released" when it keeps its window. */
  private takeLateTearOut(windowId: string, phase: TearOutPhase): void {
    const released = this.releasedWatchedDrag;
    if (released === null || released.windowId !== windowId) return;
    if (phase === "released" && !released.isDetached) {
      const start = released.placementAtStart;
      this.dispatch({ type: "window_frame_set", windowId, frame: start.frame });
      if (start.state !== "NORMAL") this.dispatch({ type: "window_state_set", windowId, state: start.state });
      this.detachDraggedWindow(windowId);
    } else if (phase === "in" && released.isDetached) {
      this.bringBackDraggedWindow(windowId);
    } else {
      return;
    }
    this.releasedWatchedDrag = null;
    this.notifyListeners();
  }

  /** Back inside, or cancelled while out: the window is on the desktop again, raised (its state kept, so a
   *  snapped window that un-snapped mid-drag is still where the drag has it), saved at once so the file never
   *  says a window is out while the desktop shows it. */
  private bringBackDraggedWindow(windowId: string): void {
    if (!placementOf(this.state.layout, windowId).is_detached) return;
    this.dispatch({ type: "window_raised", windowId });
    void this.flushPendingSave();
  }

  getState(): DesktopState {
    return this.state;
  }

  getMetrics(): ThemeMetrics {
    return this.metrics;
  }

  getBackdropSize(): PixelSize {
    return this.backdrop;
  }

  /** The letterbox a viewed desktop is drawn in (the multiplayer spec, section 8.3): the owner's backdrop scaled
   *  down to fit this one and centred, or null while this window views nothing, or views a desktop whose owner's
   *  client never reported its size (drawn at this backdrop's size then, as before). The desktop layout's alone:
   *  the phone layout and a pulled-out window's shell draw no stage to scale. */
  viewingLetterbox(): Letterbox | null {
    if (this.isPhoneLayout() || this.soloWindowId !== null) return null;
    if (this.viewedViewport === null || this.viewedDesktop() === null) return null;
    return letterboxFor(this.viewedViewport, this.backdrop);
  }

  /** The backdrop the frames are fractions of: the owner's while a viewed desktop is drawn in a letterbox, else
   *  this one. */
  frameBackdrop(): PixelSize {
    return this.viewingLetterbox()?.size ?? this.backdrop;
  }

  getGesture(): ActiveGesture | null {
    return this.gesture;
  }

  isLauncherOpen(): boolean {
    return this.isLauncherOpenNow;
  }

  /** Whether a text sent from the launcher's field is still on its way to its app (``sendLauncherText``). */
  isLauncherSending(): boolean {
    return this.isLauncherSendingNow;
  }

  /** How many times the shell has said what the desktops are; changes only with a ``desktops_updated``. */
  getDesktopsRevision(): number {
    return this.desktopsRevision;
  }

  /** How many times the shell has handed over a layout, which carries this client's paths for independent windows. */
  getLayoutLoadsRevision(): number {
    return this.layoutLoadsRevision;
  }

  gridDimensions(): GridDimensions {
    return gridDimensions(this.frameBackdrop(), this.metrics);
  }

  /** What a toast about ``app``, stopped and not started by the workspace on a request, says: that it isn't running,
   *  and the next step the workspace has. That is an agent asked to start it, in the chat about the app, unless the
   *  app is the one agents are asked through, which can only be reported. */
  stoppedNotice(app: AppRecord): FailureNotice {
    return this.noticeOf({ message: stoppedSentence(app), details: null, isHelpOwed: true }, [], {
      agent: { about: app, windowId: null },
      task: { label: STOPPED_ASK_LABEL, request: agentFixTask(stoppedFixRequest(app)) },
    });
  }

  /** What a window of ``app``, stopped and not started by the workspace on a request, shows in place of its page: the
   *  shared failure state saying it isn't running, its remedy an agent asked to start it (through the window's
   *  ``windowFailureConnection``). */
  stoppedFailureState(app: AppRecord): PageFailureState {
    return {
      failure: { message: stoppedSentence(app), details: null, isHelpOwed: true },
      request: stoppedFixRequest(app),
      askLabel: STOPPED_ASK_LABEL,
    };
  }

  /** What a window of ``appName``, an app the app list no longer has, says in place of its page: that the app
   *  couldn't be found (the list drops an app taken out and one whose record could not be read alike, so no removal
   *  is claimed). It owes help, the window being stuck: an agent, through ``failureConnection``. */
  goneAppFailure(appName: string): ShownFailure {
    return {
      message: appNotFoundSentence("This app", null),
      details: `The window shows the app registered as "${appName}", which the workspace's app list does not have.`,
      isHelpOwed: true,
    };
  }

  /** What the shared in-page failure state asks through where the shell draws one in its own page (a window whose app
   *  is gone, a dialog's list that could not load): an agent is asked as an ask with no window is, in the main chat,
   *  wherever any app takes one, and a refused ask is toasted; a bug report opens wherever the embedder opens one. */
  readonly failureConnection: FailureConnection = this.windowFailureConnection(null);

  /** ``failureConnection`` for a failure state in the window ``windowId``: an ask about the window's app goes to the
   *  chat about it, beside the window, as a page's ask from it does, and none can be asked where it would go through
   *  that app itself (Chat). */
  windowFailureConnection(windowId: string | null): FailureConnection {
    const aboutApp = (): AppRecord | undefined => {
      const found = windowId === null ? null : findWindow(this.state, windowId);
      return found === null ? undefined : appByName(this.state, found.window.app);
    };
    return {
      hasShell: () => {
        const about = aboutApp();
        return about === undefined ? freeTextRowsOf(openableApps(this.state)).length > 0 : !this.isAskedThrough(about);
      },
      askAgent: async (text, delivery) => {
        const outcome = await this.askAgent(text, windowId, delivery);
        if (!outcome.isOpened) this.showAskFailure(outcome.failure, text, windowId);
        return outcome;
      },
      canReportBug: () => this.canReportBug,
      reportBug: (failure) => this.reportBug(failure),
    };
  }

  /** Whether ``app`` is the one an ask about it would be sent through (the app of the launch ``askAgent`` runs for
   *  it, Chat on a stock workspace), or there is none, so no agent can be asked about it. */
  private isAskedThrough(app: AppRecord): boolean {
    const through = this.askLaunchAbout(app) ?? freeTextRowsOf(openableApps(this.state))[0];
    return through === undefined || through.app.name === app.name;
  }

  /** Whether this shell can stop and start the app: supervised, not critical, not inside a critical program, and
   *  not from a preview shell, whose stop and start would reach the live workspace's supervisord. */
  canStopApp(app: AppRecord): boolean {
    return !isPreviewShell() && isAppStoppable(this.state, app);
  }

  /** The rectangle a placement renders at, in backdrop pixels (the fit applied, and the content fit to a window
   *  that takes its page's height; the whole viewport for a fullscreen window). A viewed desktop's fullscreen window
   *  fills its letterbox instead: the letterbox is the owner's backdrop alone, and the viewer's taskbar keeps "Stop
   *  viewing" (the multiplayer spec, 8.3). */
  renderedRect(placement: Placement): PixelRect {
    const stateFrame = frameForState(placement.frame, placement.state);
    const metrics = this.fitMetricsOf(placement.window_id);
    const rect =
      this.viewedDesktop() === null
        ? fitStateFrame(stateFrame, this.backdrop, metrics)
        : fitFrameToBackdrop(backdropFrameOf(stateFrame), this.frameBackdrop(), metrics);
    const contentFittedHeight = this.contentFittedHeightOf(placement);
    if (contentFittedHeight === null) return rect;
    return contentFittedRect(rect, contentFittedHeight, this.frameBackdrop(), metrics);
  }

  private contentFittedHeightOf(placement: Placement): number | null {
    const windowId = placement.window_id;
    if (placement.state !== "NORMAL" || this.heightsSetByHand.has(windowId)) return null;
    if (!windowSettingsOf(this.state, windowId).fits_content_height) return null;
    const contentHeight = this.contentSizeByWindowId.get(windowId)?.height;
    const chromeHeight = this.chromeHeightByWindowId.get(windowId);
    return contentHeight === undefined || chromeHeight === undefined ? null : contentHeight + chromeHeight;
  }

  /** The frame a placement keeps for when it is normal, at the height it is drawn at then. */
  private keptFrameAsDrawn(placement: Placement): Frame {
    const contentFittedHeight = this.contentFittedHeightOf({ ...placement, state: "NORMAL" });
    if (contentFittedHeight === null) return placement.frame;
    return { ...placement.frame, height: contentFittedHeight / Math.max(this.backdrop.height, 1) };
  }

  /** The metrics a window is fitted and resized by: a window under the compact title bar has the smaller minimum
   *  size. */
  private fitMetricsOf(windowId: string): FitMetrics {
    if (windowSettingsOf(this.state, windowId).title_bar !== "compact") return this.metrics;
    return {
      ...this.metrics,
      windowMinWidth: this.metrics.compactWindowMinWidth,
      windowMinHeight: this.metrics.compactWindowMinHeight,
    };
  }

  /** Whether a fullscreen window is on the active desktop's screen: the desktop then paints over the taskbar's
   *  band, which the backdrop otherwise clips. Never while viewing somebody else's desktop: their fullscreen window
   *  is drawn inside the letterbox, and the viewer's taskbar keeps "Stop viewing" (the multiplayer spec, 8.3). */
  isFullscreenShown(): boolean {
    if (this.viewedDesktop() !== null) return false;
    return activePlacements(this.state).some(
      (placement) => isPlacementShown(placement) && placement.state === "FULLSCREEN",
    );
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  }

  setPageDriver(driver: PageDriver | null): void {
    this.pageDriver = driver;
  }

  dispatch(event: DesktopEvent): void {
    // A solo shell leaves the desktop's arrangement to the client's main window; only its own window's detach
    // and reattach are its to write.
    if (this.soloWindowId !== null && PLACEMENT_EDIT_EVENTS.has(event.type)) {
      const isOwnWindow = "windowId" in event && event.windowId === this.soloWindowId;
      const isOwnVerb = event.type === "window_detached" || event.type === "window_reattached";
      if (!isOwnWindow || !isOwnVerb) return;
    }
    // A phone shows windows without placing them, so a laptop client never sees anything move.
    if (this.isPhoneLayout() && PLACEMENT_EDIT_EVENTS.has(event.type)) return;
    const next = reduceDesktopState(this.state, event);
    if (next === this.state) return;
    // Only an event that changed the layout re-arms the debounce: a broadcast landing while a save
    // waits (every page's location report is one) must not push the save back.
    const isLayoutChanged = next.layoutVersion !== this.state.layoutVersion;
    const isDesktopsChanged = next.desktops !== this.state.desktops;
    this.state = next;
    this.placeDeclaredWindows();
    if (isDesktopsChanged) this.forgetClosedWindowHeights();
    if (isLayoutChanged && isLayoutDirty(next)) this.scheduleSave();
    this.notifyListeners();
    this.followShownWindow();
  }

  /** Place each window of the active desktop this client has never placed whose app declares where its windows
   *  first show, as the shell's read of the layout does, so a restore from the taskbar lands it there. Only where
   *  this window arranges its own desktop on a measured backdrop. */
  private placeDeclaredWindows(): void {
    const backdrop = this.knownBackdrop();
    if (backdrop === null || this.isPhoneLayout() || this.soloWindowId !== null || this.viewedDesktop() !== null) {
      return;
    }
    this.state = withDeclaredWindowsPlacedIn(this.state, backdrop);
  }

  /** The backdrop's size once it is measured, else null. */
  private knownBackdrop(): PixelSize | null {
    return this.backdrop.width > 0 && this.backdrop.height > 0 ? this.backdrop : null;
  }

  /** Whether this shell draws the phone layout: the phone mode, and not a solo shell (which shows its one window
   *  whatever the viewport). */
  isPhoneLayout(): boolean {
    return this.state.modes.isPhone && this.soloWindowId === null;
  }

  /** Keep what the phone shows honest after any change: a shown window that no desktop holds any longer sends the
   *  phone home, a pinned window that is not the active desktop's gives way to its app's pinned window there (the
   *  phone lists only those), and a window an agent op showed before the desktops that hold it arrived is shown once
   *  they do. */
  private followShownWindow(): void {
    if (!this.isPhoneLayout() || !this.state.isDesktopsLoaded) return;
    const pending = this.pendingPhoneShowId;
    if (pending !== null && findWindow(this.state, pending) !== null) {
      this.showOnPhone({ kind: "window", windowId: pending });
      return;
    }
    if (isShownWindowGone(this.state)) {
      // A sheet open when the window went (its own X, Close all, another client's close) stays open over home.
      const sheet = this.state.phone.sheet;
      this.showOnPhone({ kind: "home" });
      if (sheet !== null) this.openPhoneSheet(sheet);
      return;
    }
    const shown = shownWindowOf(this.state);
    if (shown?.is_pinned !== true) return;
    const pinned = pinnedWindowOf(this.state, shown.app);
    if (pinned !== null && pinned.id !== shown.id) this.showOnPhone({ kind: "window", windowId: pinned.id });
  }

  /** Put ``shown`` on the phone's screen and record it with the shell, which keeps it as this client's history: a
   *  reload lands there, and an agent reading the client sees it. Closes any open sheet. */
  showOnPhone(shown: PhoneShown): void {
    this.pendingPhoneShowId = null;
    this.isLandingProvisional = false;
    this.dispatch({ type: "phone_shown", shown });
    this.recordShownWithShell(shown);
  }

  private recordShownWithShell(shown: PhoneShown): void {
    const windowId = shown.kind === "window" ? shown.windowId : null;
    void this.deps.api.recordShown(this.deps.clientId, windowId).catch((error: unknown) => {
      console.warn("[si] could not record what the phone shows", error);
    });
  }

  /** Take the shell's record of what this client showed. A phone showing something the record does not end on (a
   *  show whose recording failed, or one this read overtook) keeps it as the newest entry and records it again, so
   *  the shell, the windows sheet's order and the screen agree. */
  private takeShownHistory(history: readonly string[]): void {
    const shown = this.state.phone.shown;
    if (
      !this.isPhoneLayout() ||
      shown === null ||
      this.isLandingProvisional ||
      history[history.length - 1] === shownHistoryEntry(shown)
    ) {
      this.dispatch({ type: "phone_history_loaded", history });
      return;
    }
    this.dispatch({ type: "phone_history_loaded", history: withShownRecorded(history, shownHistoryEntry(shown)) });
    this.recordShownWithShell(shown);
  }

  goHome(): void {
    this.showOnPhone({ kind: "home" });
  }

  /** Show a window an agent op named, now if this client knows it, else once the desktops that hold it arrive. */
  private showOnPhoneWhenKnown(windowId: string): void {
    if (findWindow(this.state, windowId) !== null) {
      this.showOnPhone({ kind: "window", windowId });
      return;
    }
    this.pendingPhoneShowId = windowId;
  }

  /** Where the phone lands: what this client recorded last, else the pinned chat window, else home. Taken without
   *  recording, since the history already says it. With nothing to land on yet (there is no desktop), home,
   *  provisionally: the page is never left blank, and a later landing replaces it. */
  private landPhone(): void {
    if (!this.isPhoneLayout()) return;
    if (this.state.phone.shown !== null && !this.isLandingProvisional) return;
    const hasDesktop = this.state.isDesktopsLoaded && this.state.activeDesktopId !== null;
    if (!hasDesktop) {
      if (this.state.phone.shown === null && this.state.isDesktopsLoaded) {
        this.isLandingProvisional = true;
        this.dispatch({ type: "phone_shown", shown: { kind: "home" } });
      }
      return;
    }
    this.isLandingProvisional = false;
    this.dispatch({ type: "phone_shown", shown: phoneLanding(this.state) });
  }

  openPhoneSheet(sheet: PhoneSheet | null): void {
    this.dispatch({ type: "phone_sheet_set", sheet });
  }

  /** A home tile's tap: the app's window on this client's desktop nearest the top of its stack, else its newest
   *  window anywhere, else the launch of the app's first desktop shortcut (``appShortcutsOf``), or its first launch path
   *  when it has none. */
  async runHomeTile(appName: string): Promise<void> {
    const target = focusTargetOf(this.state, appName);
    if (target !== null) {
      this.showOnPhone({ kind: "window", windowId: target.id });
      return;
    }
    const app = appByName(this.state, appName);
    const launch = (app === undefined ? undefined : appShortcutsOf(app)[0])?.launch ?? app?.launch_paths[0]?.id;
    if (app === undefined || launch === undefined) {
      this.toast(`${this.displayNameOf(appName)} has nothing to open right now.`);
      return;
    }
    await this.runLaunch(app.name, launch, "new");
  }

  /** Close every window but the pinned one, one after another. */
  async closeAllWindows(): Promise<void> {
    const windows = this.state.desktops.flatMap((desktop) => desktop.windows.filter((window) => !window.is_pinned));
    for (const window of windows) await this.closeWindow(window.id);
  }

  /** The page came back into sight or went out of it. Back in sight, the socket is made live at once (reopened,
   *  or checked if it reads as open) and the shell's word is read again, since the pushes of the time away may
   *  never have arrived. */
  onVisibilityChange(isVisible: boolean): void {
    if (!isVisible) {
      this.isHiddenSinceConnect = true;
      return;
    }
    this.deps.socket.reviveNow();
    void this.refreshInventory();
  }

  /** The socket held while the page was out of sight, so the shown page's own connections most likely did too: a
   *  later reconnect is no reason to reload it. */
  private takeLiveConfirmed(): void {
    this.isHiddenSinceConnect = false;
  }

  /** Read the shell's word again (the inventory), taking it as a push would. Before a startup read has answered it is
   *  that read, tried again, so the window lands too. */
  private refreshInventory(): Promise<void> {
    if (!this.isBooted) return this.boot();
    if (this.inventoryRefresh === null) {
      this.inventoryRefresh = this.readInventoryAgain().finally(() => {
        this.inventoryRefresh = null;
      });
    }
    return this.inventoryRefresh;
  }

  private async readInventoryAgain(): Promise<void> {
    let inventory: Inventory;
    try {
      inventory = await this.deps.api.fetchInventory();
    } catch (error) {
      console.warn("[si] could not read the inventory again", error);
      return;
    }
    this.takeApps(inventory.apps);
    this.takeShortcuts(inventory.shortcuts);
    // As a push: a desktop deleted while the page was away moves this client to the fallback, told to the shell.
    this.takeDesktops(inventory.desktops);
    this.dispatch({ type: "workspace_name_updated", workspaceName: inventory.workspace_name });
    const own = inventory.clients.find((client) => client.id === this.deps.clientId);
    if (own !== undefined) this.takeShownHistory(own.shown_history);
    // A window that never got onto a desktop (there was none) gets onto one now, as the
    // start would have put it, and a phone that could only land home provisionally lands.
    if (this.state.activeDesktopId === null) {
      const chosen = chooseInitialDesktopId(inventory.desktops, null, own?.active_desktop ?? null);
      if (chosen !== null) await this.switchDesktop(chosen, "landing");
    }
    this.landPhone();
  }

  /** Schedule a redraw, telling the shown-theme listeners first when the shown theme changed. */
  private redraw(): void {
    this.noteShownTheme();
    this.deps.redraw();
  }

  private notifyListeners(): void {
    for (const listener of this.listeners) listener();
    this.redraw();
    this.reportDetachedWindows();
  }

  /** Tell the embedder which windows of the active desktop are pulled out, when that changed. Only once the
   *  layout is known and, in a solo shell, its first load has settled and no reattach save is on its way: a
   *  report without the solo window (before the layout loads, between a first load that does not yet say it
   *  is out and the desktop's word, or before its own reattach has landed) would read, in that window's own
   *  desktop window, as its window having been brought back, and the chrome closes that window on it. */
  private reportDetachedWindows(): void {
    if (!this.state.isLayoutLoaded || this.isSoloFirstLayoutPending || this.isReportHeldForSave) return;
    const report = detachedWindowsOf(this.state);
    const serialized = JSON.stringify(report);
    if (serialized === this.lastReportedDetached) return;
    this.lastReportedDetached = serialized;
    this.popOut.reportDetachedWindows(report);
  }

  setBackdropSize(size: PixelSize): void {
    if (size.width === this.backdrop.width && size.height === this.backdrop.height) return;
    this.backdrop = size;
    this.scheduleViewportReport();
    this.placeDeclaredWindows();
    this.notifyListeners();
  }

  /** Report the backdrop's size to the shell (the multiplayer spec, section 8.3), so a window viewing one of this
   *  client's desktops can draw the layout at it. Only the desktop layout's: a phone's or a pulled-out window's
   *  host is no desktop's backdrop. The first report goes as soon as the backdrop is measured and the arrival has
   *  settled; a resize reports where it settles. */
  private scheduleViewportReport(): void {
    if (this.viewportReportTimer !== null) {
      clearTimeout(this.viewportReportTimer);
      this.viewportReportTimer = null;
    }
    if (!this.isArrivalSettled || this.isPhoneLayout() || this.soloWindowId !== null) return;
    if (this.knownBackdrop() === null) return;
    if (this.lastReportedViewport === null) {
      this.reportViewport();
      return;
    }
    this.viewportReportTimer = setTimeout(() => {
      this.viewportReportTimer = null;
      this.reportViewport();
    }, VIEWPORT_REPORT_DEBOUNCE_MS);
  }

  private reportViewport(): void {
    const size = this.backdrop;
    const last = this.lastReportedViewport;
    if (last !== null && last.width === size.width && last.height === size.height) return;
    this.lastReportedViewport = size;
    void this.deps.api.reportViewport(this.deps.clientId, size).catch((error: unknown) => {
      console.warn("[si] could not report the backdrop size", error);
    });
  }

  setThemeMetrics(metrics: ThemeMetrics, modes: RenderModes): void {
    this.metrics = metrics;
    // A gesture of the desktop does not carry over into the phone layout, which has none to finish it.
    if (modes.isPhone) this.cancelGesture();
    // The modes event always yields a new state, so the dispatch notifies and redraws.
    this.dispatch({ type: "render_modes_changed", modes });
    this.landPhone();
    void this.leaveOthersDesktopOnPhone();
    // A report waiting when the phone layout came must not go out; one that is due goes once it is gone.
    this.scheduleViewportReport();
  }

  /** The phone layout never views (the multiplayer spec, section 8.3): a phone-width window whose active desktop
   *  is somebody else's lands on the desktop it left for it, else the viewer's first own desktop, else the one the
   *  shell seeds for a visitor with none; the letterbox and the way back go with the viewing. Nothing until a
   *  heartbeat has said who the viewer is, and nothing on a desktop of their own. */
  private async leaveOthersDesktopOnPhone(): Promise<void> {
    const desktop = activeDesktop(this.state);
    if (!this.isPhoneLayout() || desktop === null || getOwnIdentity() === null || this.isOwnDesktop(desktop)) return;
    this.viewedViewport = null;
    const target = await this.wayBackOrOwnDesktop();
    if (target !== null && target !== this.state.activeDesktopId) await this.switchDesktop(target, "landing");
  }

  /** Resolves once the app list has landed, with the bootstrap's inventory read or the socket's first
   *  ``apps_updated``, whichever comes first. A ``start`` that failed to read the inventory resolves without
   *  it, so a caller that needs the apps (which of them take the Imbue Studio chrome's messages) waits on this too. */
  whenAppsLoaded(): Promise<void> {
    return this.appsLoaded;
  }

  /** Connect, post this client's arrival, read the inventory (the apps, the desktops, every person's shortcuts,
   *  and this client's record), land on the deep link's desktop else the one the shell answered, fetch the
   *  layout, and honour the deep link's open or launch. The apps come with the inventory rather than waiting on
   *  the socket, so a shortcut is never drawn for an app the page does not know yet. */
  async start(deepLink: DeepLink): Promise<void> {
    this.deps.socket.connect({
      onConnected: () => this.takeConnected(),
      onLiveConfirmed: () => this.takeLiveConfirmed(),
      onAppsUpdated: (apps) => this.takeApps(apps),
      onDesktopsUpdated: (desktops) => this.takeDesktops(desktops),
      onShortcutsUpdated: (shortcutsByPerson) => this.takeShortcuts(shortcutsByPerson),
      onPlacementsUpdated: (event) => this.takePlacementsUpdated(event),
      onActiveDesktopChanged: (event) => this.takeActiveDesktopChanged(event),
      onClientEntriesChanged: (event) => this.takeClientEntriesChanged(event),
      onAvatarStatus: (status) => this.dispatch({ type: "avatar_status_updated", status }),
      onAvatarSelectionChanged: (design) => {
        this.avatarSelectionPushes += 1;
        this.dispatch({ type: "avatar_selection_updated", design, defaultDesign: null });
      },
      onUpdateNoticeChanged: (wire) =>
        this.dispatch({ type: "update_notice_changed", notice: wire === null ? null : noticeFromWire(wire) }),
      onResourceGaugeChanged: (view) => {
        applyResourceGauge(resourceGaugeFromWire(view), this.deps.redraw);
        this.deps.redraw();
      },
      onThemesChanged: (catalog) => {
        this.themeCatalogChanges += 1;
        this.takeThemeCatalog(catalog);
      },
      onKeybindingsChanged: () => {
        void refreshShellKeybindings();
        this.pageDriver?.broadcastKeybindingsChanged();
      },
      onLayoutOp: (event) => this.handleLayoutOp(event),
      onPresenceUpdated: (users) => this.takePresence(users),
      onRosterUpdated: (participants) => this.takeRoster(participants),
      // A client left (its socket closed, or its record was pruned) while its person may still be here on another:
      // the listing is read again, so a ring their viewing window held is let go of.
      onClientsUpdated: () => void this.refreshClients(),
      onChatsActivity: (chats) => {
        applyChatsActivity(chats);
        this.deps.redraw();
      },
      onBubble: (bubble) => this.takeBubble(bubble),
    });
    void this.loadAvatarSelection();
    void this.loadThemes();
    this.bootDeepLink = deepLink;
    await this.boot();
  }

  /** The startup read, one at a time: a call while one is under way joins it, and one after a read answered does
   *  nothing. */
  private boot(): Promise<void> {
    if (this.isBooted) return Promise.resolve();
    if (this.bootRead === null) {
      this.bootRead = this.readAndLand().finally(() => {
        this.bootRead = null;
      });
    }
    return this.bootRead;
  }

  /** Arrive (until an arrival has been answered), read the inventory, and land; a read that failed is told in the
   *  backdrop and tried again. */
  private async readAndLand(): Promise<void> {
    this.clearBootRetry();
    const entryPushesBefore = this.entryPushes;
    // The arrival comes first: it may seed a desktop for this user, which the inventory read then includes.
    if (this.bootArrival === null) {
      try {
        this.bootArrival = await this.deps.api.arrive();
      } catch (error) {
        console.warn("[si] the shell could not settle where this client lands", error);
      }
      // The arrival wrote this client's record, which the backdrop size report (measured already, as a rule) needs.
      this.isArrivalSettled = true;
      this.scheduleViewportReport();
    }
    let inventory: Inventory;
    try {
      inventory = await this.deps.api.fetchInventory();
    } catch (error) {
      console.warn("[si] could not read the inventory", error);
      this.takeBootFailure(describeRequestFailure(error, "read"));
      return;
    }
    this.isBooted = true;
    this.bootFailure = null;
    this.bootUnansweredSince = null;
    await this.land(inventory, this.bootArrival, entryPushesBefore);
  }

  /** Tell why the startup read failed until a read answers, trying it again after a wait that grows to
   *  ``BOOT_RETRY_CAP_MS`` (a reconnect of the socket tries it at once). */
  private takeBootFailure(failure: Failure): void {
    this.bootFailure = failure;
    this.bootUnansweredSince ??= Date.now();
    const delay = this.bootRetryDelayMs;
    this.bootRetryDelayMs = Math.min(delay * 2, BOOT_RETRY_CAP_MS);
    this.bootRetryTimer = setTimeout(() => {
      this.bootRetryTimer = null;
      void this.boot();
    }, delay);
    this.notifyListeners();
  }

  private clearBootRetry(): void {
    if (this.bootRetryTimer === null) return;
    clearTimeout(this.bootRetryTimer);
    this.bootRetryTimer = null;
  }

  /** Take the inventory a startup read answered and land: on the deep link's desktop else the one the shell
   *  answered, with the layout fetched, then the deep link's open or launch. */
  private async land(inventory: Inventory, arrival: ClientArrival | null, entryPushesBefore: number): Promise<void> {
    // The apps and the shortcuts before the desktops, so the first draw of a desktop already has its owner's
    // shortcuts and knows every app.
    this.takeApps(inventory.apps);
    this.takeShortcuts(inventory.shortcuts);
    this.desktopsRevision += 1;
    this.dispatch({ type: "desktops_updated", desktops: inventory.desktops });
    this.dispatch({ type: "workspace_name_updated", workspaceName: inventory.workspace_name });
    this.replacedDesktop = replacedDesktopOf(arrival);
    this.clients = inventory.clients;
    const own = inventory.clients.find((client) => client.id === this.deps.clientId);
    this.takeFetchedEntries(own, entryPushesBefore);
    if (own !== undefined) {
      this.takeShownHistory(own.shown_history);
      this.hearDesktopRevision(own.desktop_revision);
    }
    // The shell's answer says where this client lands; without one (the arrival failed), the recorded desktop.
    // A solo shell lands on the desktop that holds its window, wherever the client is.
    const landing = arrival?.desktop_id ?? own?.active_desktop ?? null;
    const soloDesktopId =
      this.soloWindowId === null
        ? null
        : (inventory.desktops.find((desktop) => desktop.windows.some((window) => window.id === this.soloWindowId))
            ?.id ?? null);
    const deepLink = this.bootDeepLink ?? { desktopId: null, open: null, launch: null };
    // A phone never picks a desktop: its active one is only ever the one the shell assigns on arrival.
    const deepLinkDesktopId = this.isPhoneLayout() ? null : deepLink.desktopId;
    const chosen = chooseInitialDesktopId(inventory.desktops, soloDesktopId ?? deepLinkDesktopId, landing);
    if (chosen === null) {
      this.landPhone();
      return;
    }
    await this.switchDesktop(chosen, "landing");
    this.landPhone();
    if (deepLink.open === null && deepLink.launch === null) return;
    await this.appsLoaded;
    await this.applyDeepLink(deepLink);
  }

  /** The socket (re)opened: the shell hears which desktop this client is on. The first connect leaves
   *  the rest to ``start``; a reconnect resynchronises, since the messages of the time apart are gone
   *  with the socket (the shell resends the apps and desktops itself). Before a startup read has answered, a
   *  connect is the shell answering again, so a read nothing answered is tried at once. */
  private takeConnected(): void {
    // A solo shell's socket is still its client's: registered as a pop-out's, the ops aimed at the client reach it.
    if (this.soloWindowId !== null) this.deps.socket.reportPopOut();
    const wasHidden = this.isHiddenSinceConnect;
    this.isHiddenSinceConnect = false;
    if (!this.isBooted && this.bootFailure !== null) void this.boot();
    if (this.hasSocketConnected) {
      // Before a startup read has answered there is nothing to resynchronise: that read lands the window.
      if (!this.isBooted) return;
      void this.resyncAfterReconnect();
      const shown = shownWindowOf(this.state);
      if (wasHidden && this.isPhoneLayout() && shown !== null) this.pageDriver?.reload(shown.id);
      return;
    }
    this.hasSocketConnected = true;
    this.reportMove("");
  }

  /** The client record is the shell's word after a reconnect: another window of this client may have switched
   *  desktops meanwhile (the ``active_desktop_changed`` is gone), and reporting this window's own desktop would move
   *  the whole client back to it. So the recorded desktop is adopted as a push when it differs and is newer than
   *  anything this window heard. A record no newer says nothing the window has not taken, and the window's own
   *  desktop may be a switch whose report went down with the socket: it is reported as a move unless the record
   *  already names it. News heard on the new socket while the record was being read, or while the pending save is
   *  awaited, is newer than what this window had: the window follows it and only registers its connection here,
   *  since its desktop may still be the one the news moved the client off.
   *  The layout is read again either way, for the ``placements_updated`` missed, and the record's entries, the
   *  workspace's selection, and the theme catalog too, for the ``client_entries_changed``,
   *  ``avatar_selection_changed``, and ``themes_changed`` missed (the server resends the rest). */
  private async resyncAfterReconnect(): Promise<void> {
    let recorded: string | null = null;
    let isRecordedNewer = false;
    let isResetUnderPage = false;
    const entryPushesBefore = this.entryPushes;
    const heardBeforeRead = this.desktopRevisionHeard;
    try {
      const clients = await this.deps.api.fetchClients();
      const own = clients.find((client) => client.id === this.deps.clientId);
      this.takeFetchedEntries(own, entryPushesBefore);
      if (own !== undefined) this.takeShownHistory(own.shown_history);
      // The shell only ever raises a record's revision, so one below what this window had heard (or no record at
      // all) means the record was reset under the page, restored or pruned: the shell counts again from there.
      const recordedRevision = own?.desktop_revision ?? 0;
      isResetUnderPage = this.desktopRevisionHeard === heardBeforeRead && recordedRevision < this.desktopRevisionHeard;
      if (isResetUnderPage) this.desktopRevisionHeard = recordedRevision;
      isRecordedNewer = this.hearDesktopRevision(recordedRevision);
      recorded = own?.active_desktop ?? null;
    } catch (error) {
      console.warn("[si] could not read the client records after reconnecting", error);
    }
    const heardAfterRead = this.desktopRevisionHeard;
    void this.loadAvatarSelection();
    void this.loadThemes();
    // The desktop shown is read after the save: a follow of news heard meanwhile waits on it to move the window.
    await this.flushPendingSave();
    // News is counted from the record when it set what this window has heard, newer or reset.
    const isNewsHeard =
      this.desktopRevisionHeard > (isRecordedNewer || isResetUnderPage ? heardAfterRead : heardBeforeRead);
    const isRecordedKnown = recorded !== null && this.state.desktops.some((desktop) => desktop.id === recorded);
    // A solo shell stays on its window's desktop: the recorded one is the main window's, and a report from
    // any other desktop would omit the solo window, which the chrome reads as its return.
    const isRecordedAdopted =
      this.soloWindowId === null &&
      isRecordedKnown &&
      isRecordedNewer &&
      !isNewsHeard &&
      recorded !== this.state.activeDesktopId;
    if (recorded !== null && isRecordedAdopted) {
      await this.switchDesktop(recorded, "follow");
      return;
    }
    // A window already on the recorded desktop has nothing to re-assert, and a move would undo any switch another
    // window made after the read.
    const isOnRecorded = isRecordedKnown && recorded === this.state.activeDesktopId;
    if (isNewsHeard || isOnRecorded) this.reportFollowedDesktop();
    else this.reportMove("");
    await this.refetchLayout();
  }

  private takeApps(apps: readonly AppRecord[]): void {
    const themingBefore = new Map(this.state.apps.map((app) => [app.name, app.theming]));
    this.dispatch({ type: "apps_updated", apps });
    this.markAppsLoaded();
    this.dismissNotesOfRunningApps();
    for (const app of apps) {
      const before = themingBefore.get(app.name);
      if (before !== undefined && before !== app.theming) this.pageDriver?.resendTheme(app.name);
    }
  }

  /** Turn a themeable app's theming on or off; every client sends its pages the theme again when the app list says
   *  so. */
  async setAppTheming(app: string, isOn: boolean): Promise<void> {
    await this.deps.api.setAppTheming(app, isOn);
  }

  /** Who is here changed: the clients are read again too, so a ring follows a viewer who left. */
  private takePresence(users: PresentUser[]): void {
    applyPresence(users);
    this.redraw();
    void this.refreshClients();
  }

  /** The bubbles up now, oldest first; the view stacks them upward over the tray. */
  getBubbles(): BubbleStack {
    return this.bubbles;
  }

  /** The tray entries hopping now: they just became connected, or just said something (the multiplayer spec,
   *  sections 6.2 and 6.5). */
  getHopping(): ReadonlySet<string> {
    return this.hopping;
  }

  /** The roster the shell pushed: the entries that became connected since the last push hop; the first push with
   *  anyone connected is an arrival of nobody. */
  private takeRoster(participants: RosterParticipant[]): void {
    const connected = new Set(participants.filter((entry) => entry.is_connected).map((entry) => entry.key));
    const arrived = this.connectedKeys.size === 0 ? [] : [...connected].filter((key) => !this.connectedKeys.has(key));
    this.connectedKeys = connected;
    applyRoster(participants);
    this.hop(arrived);
    this.deps.redraw();
  }

  /** The tray entries of ``keys`` hop for ``TRAY_HOP_MS``; a hop under way is restarted. */
  private hop(keys: readonly string[]): void {
    if (keys.length === 0) return;
    this.hopping = new Set([...this.hopping, ...keys]);
    if (this.hopTimer !== null) clearTimeout(this.hopTimer);
    this.hopTimer = setTimeout(() => {
      this.hopTimer = null;
      this.hopping = new Set();
      this.deps.redraw();
    }, TRAY_HOP_MS);
  }

  /** Somebody just said something, or a chat notified the user: their entry hops, and when it is a notification
   *  or mentions the viewer their bubble is raised or refreshed (S11) and the next timeout is armed. A bubble for
   *  the chat the user is looking at says nothing they cannot already see, so it is not raised -- unless it
   *  mentions the viewer, whose mark must not be missable. */
  private takeBubble(bubble: BubbleWire): void {
    this.hop([bubble.speaker]);
    const viewer = getOwnParticipant();
    const isRaised =
      raisesBubble(bubble, viewer) && (isMentionOf(bubble, viewer) || !isChatOnScreen(this.state, bubble.chat_id));
    if (isRaised) {
      this.setBubbles(withBubble(this.bubbles, bubble, viewer, Date.now()));
    } else {
      this.deps.redraw();
    }
  }

  /** Put a speaker's bubble away: it was dismissed, or clicked. */
  dismissBubble(speaker: string): void {
    this.setBubbles(withoutSpeaker(this.bubbles, speaker));
  }

  /** A bubble was clicked: the chat it was said in is shown with its composer focused, which puts it away along
   *  with every other bubble pointing at that chat; when nothing can show the chat it stays, so a mention of the
   *  viewer is not lost to a click that opened nothing. */
  openBubble(speaker: string): void {
    const bubble = this.bubbles.find((candidate) => candidate.speaker === speaker);
    if (bubble === undefined) return;
    // The chat would be shown on the viewed desktop; the bubble stays up for after the viewing.
    if (this.refuseWhileViewing("open a chat")) return;
    void this.showChat(bubble.chatId);
  }

  private setBubbles(next: BubbleStack): void {
    this.bubbles = next;
    this.armBubbleTimer();
    this.deps.redraw();
  }

  /** Arm one timer for the next bubble to time out; none while every bubble up is a mention of the viewer. */
  private armBubbleTimer(): void {
    if (this.bubbleTimer !== null) {
      clearTimeout(this.bubbleTimer);
      this.bubbleTimer = null;
    }
    const expiry = nextExpiryOf(this.bubbles);
    if (expiry === null) return;
    this.bubbleTimer = setTimeout(
      () => {
        this.bubbleTimer = null;
        this.setBubbles(withoutExpired(this.bubbles, Date.now()));
      },
      Math.max(0, expiry - Date.now()),
    );
  }

  /** The clients as last read. */
  getClients(): readonly ClientRecord[] {
    return this.clients;
  }

  /** Read the clients again: a person's card opens on what they are looking at now. The listing overtakes the
   *  moves heard before the read began; one heard while it was on its way is newer than the listing and stays. */
  async refreshClients(): Promise<void> {
    const heardBeforeRead = new Map(this.clientDesktopsHeard);
    try {
      this.clients = await this.deps.api.fetchClients();
    } catch (error) {
      console.warn("[si] could not read the client records", error);
      return;
    }
    for (const [clientId, desktopId] of heardBeforeRead) {
      if (this.clientDesktopsHeard.get(clientId) === desktopId) this.clientDesktopsHeard.delete(clientId);
    }
    this.deps.redraw();
  }

  /** The desktop a known client is on: the news heard since the clients were read, else what the read said. */
  private desktopOfClient(client: ClientRecord): string | null {
    return this.clientDesktopsHeard.get(client.id) ?? client.active_desktop;
  }

  /** The keys of the roster entries whose desktop some connected client of somebody else is viewing (the
   *  multiplayer spec, section 8.3): the tray rings them in their colour. */
  viewedOwnerKeys(): ReadonlySet<string> {
    const roster = getRoster();
    const keys = new Set<string>();
    for (const client of this.clients) {
      if (!client.is_connected) continue;
      const desktopId = this.desktopOfClient(client);
      const desktop = desktopId === null ? null : desktopById(this.state, desktopId);
      const owner = desktop === null ? null : ownerEntryOf(desktop, roster);
      if (owner !== null && !isClientOf(owner, client)) keys.add(owner.key);
    }
    return keys;
  }

  /** Whether the desktop is the viewer's own (section 8.1). */
  isOwnDesktop(desktop: Desktop): boolean {
    return isOwnDesktop(desktop, getOwnIdentity());
  }

  /** The viewer's own desktops, in the shell's order. */
  ownDesktops(): Desktop[] {
    return ownDesktops(this.state.desktops, getOwnIdentity());
  }

  /** The desktop this window is viewing: the active one, when it is not the viewer's own (section 8.3); null on
   *  one of the viewer's own, and until a heartbeat has said who the viewer is, so a visitor's page does not wear
   *  the viewing chrome on their own desktop while the first heartbeat is on its way. The phone layout never
   *  views: it is on its way off somebody else's desktop (``leaveOthersDesktopOnPhone``) the moment it finds
   *  itself there. */
  viewedDesktop(): Desktop | null {
    const desktop = activeDesktop(this.state);
    if (desktop === null || getOwnIdentity() === null || this.isPhoneLayout()) return null;
    return this.isOwnDesktop(desktop) ? null : desktop;
  }

  /** Start or stop the viewed desktop's fallback refresh, to match whether this window is viewing one. */
  private syncViewingRefresh(): void {
    const isViewing = this.viewedDesktop() !== null;
    if (isViewing && this.viewingRefreshTimer === null) {
      this.viewingRefreshTimer = setInterval(() => {
        if (this.viewedDesktop() !== null) void this.refetchLayout();
      }, VIEWING_REFRESH_INTERVAL_MS);
    } else if (!isViewing && this.viewingRefreshTimer !== null) {
      clearInterval(this.viewingRefreshTimer);
      this.viewingRefreshTimer = null;
    }
  }

  /** The first heartbeat has said who the viewer is (or who they are changed): until then the active desktop read
   *  as the viewer's own, so a window that landed straight on somebody else's desktop re-reads its layout as the
   *  owner's now (the multiplayer spec, section 8.3). */
  takeViewerIdentityKnown(): void {
    if (this.isPhoneLayout()) {
      void this.leaveOthersDesktopOnPhone();
    } else if (this.viewedDesktop() !== null) {
      // An overview opened before the answer landed would keep its tiles outside the stage the viewing
      // transforms, and the live-page layer could not lay their pages over them.
      this.closeOverview();
      void this.refetchLayout();
    } else {
      this.syncViewingRefresh();
    }
  }

  /** Stop viewing: back to the desktop this window was on, else the viewer's first desktop, else the desktop the
   *  shell seeds for a visitor who has none left. When none of those is somewhere else to go, the window stays and
   *  a toast says why. */
  async stopViewing(): Promise<void> {
    const viewedId = this.state.activeDesktopId;
    const target = await this.wayBackOrOwnDesktop();
    if (target === null || target === viewedId) {
      // A window that moved off while the shell was asked has left already: there is nothing to tell.
      if (this.state.activeDesktopId !== viewedId) return;
      this.toast(target === null ? STOP_VIEWING_UNANSWERED_NOTICE : STOP_VIEWING_NOWHERE_NOTICE);
      return;
    }
    await this.switchDesktop(target);
  }

  isOverviewOpen(): boolean {
    return this.isOverviewOpenNow;
  }

  /** Open the overview, unless this window is viewing somebody else's desktop (the multiplayer spec, section
   *  8.3): the button is hidden then, and the keyboard's way in is refused here. */
  openOverview(): void {
    if (this.isOverviewOpenNow || this.viewedDesktop() !== null) return;
    this.isOverviewOpenNow = true;
    this.notifyListeners();
  }

  /** Close the overview and forget what it read and was confirming: every way out (Escape, the backdrop, any
   *  desktop switch) comes through here, so the next open starts afresh. */
  closeOverview(): void {
    this.overviewLayouts.clear();
    this.overviewLayoutReads.clear();
    this.overviewDeletingId = null;
    this.overviewRenamingId = null;
    if (!this.isOverviewOpenNow) return;
    this.isOverviewOpenNow = false;
    this.notifyListeners();
  }

  toggleOverview(): void {
    if (this.isOverviewOpenNow) this.closeOverview();
    else this.openOverview();
  }

  /** A desktop's layout as this client keeps it: the active one's as held, another's read from the shell (the
   *  overview's thumbnails draw every one of the viewer's desktops). */
  async readLayoutOf(desktopId: string): Promise<Layout> {
    if (desktopId === this.state.activeDesktopId && this.state.isLayoutLoaded) return this.state.layout;
    return this.deps.api.fetchPlacements(desktopId, this.deps.clientId);
  }

  /** Read this client's layout of every desktop given that the open overview has not read yet, once each; the
   *  active desktop's is the store's own. Nothing while the overview is closed. */
  ensureOverviewLayouts(desktops: readonly Desktop[]): void {
    if (!this.isOverviewOpenNow) return;
    for (const desktop of desktops) {
      if (desktop.id === this.state.activeDesktopId || this.overviewLayoutReads.has(desktop.id)) continue;
      this.overviewLayoutReads.add(desktop.id);
      void this.readLayoutOf(desktop.id)
        .then((layout) => {
          if (this.overviewLayoutReads.has(desktop.id)) this.overviewLayouts.set(desktop.id, layout);
        })
        .catch((error: unknown) => {
          console.warn(`[si] could not read the layout of ${desktop.id} for the overview`, error);
        })
        .finally(() => this.deps.redraw());
    }
  }

  /** A desktop's layout for the overview's thumbnail: the active one's as held, another's as read since the
   *  overview opened, or null while its read is on its way. */
  overviewLayoutOf(desktopId: string): Layout | null {
    if (desktopId === this.state.activeDesktopId) return this.state.layout;
    return this.overviewLayouts.get(desktopId) ?? null;
  }

  getOverviewDeletingId(): string | null {
    return this.overviewDeletingId;
  }

  /** The desktop whose deletion the overview confirms in place, or null once it is confirmed or kept. */
  setOverviewDeletingId(desktopId: string | null): void {
    this.overviewDeletingId = desktopId;
    this.deps.redraw();
  }

  getOverviewRenamingId(): string | null {
    return this.overviewRenamingId;
  }

  /** The desktop whose name the overview edits in place (a double-click or the thumbnail menu's Rename row), or
   *  null once the edit is committed or abandoned. */
  setOverviewRenamingId(desktopId: string | null): void {
    this.overviewRenamingId = desktopId;
    this.deps.redraw();
  }

  /** The chrome that frames this page has said what it can do (``minds:embedder-capabilities``). */
  setEmbedderPresent(isPresent: boolean): void {
    this.isEmbedderPresent = isPresent;
    this.deps.redraw();
  }

  /** Whether the tray draws its share button: only under a chrome that takes the share-settings message. */
  getIsEmbedderPresent(): boolean {
    return this.isEmbedderPresent;
  }

  /** Show a chat on this client, the way the Imbue Studio app's notifications do (``minds:focus-chat``): the apps
   *  registered for that message put it on screen; the shell names no app. Once the chat is to be shown, every
   *  bubble pointing at it is put away, whichever surface asked (a bubble's click, the agent card's rows): its
   *  mentions are seen (the multiplayer spec, section 7.4). When nothing shows a chat the user is told and the
   *  bubbles stay, a mention of the viewer among them until its chat opens. */
  async showChat(chatId: string): Promise<boolean> {
    if (!isEmbedderMessageHandled(this.state, FOCUS_CHAT_MESSAGE_TYPE)) {
      this.toast(NO_CHAT_APP_REASON);
      return false;
    }
    this.setBubbles(withoutChat(this.bubbles, chatId));
    return this.deliverMessage({ type: FOCUS_CHAT_MESSAGE_TYPE, chatId }, SHELL_SENDER);
  }

  /** A click on a person's tray entry (the multiplayer spec, section 7.5): a mention of them is drafted through the
   *  first launch path of the machine that takes one, pinned-first as a free-text row runs; with no such launch
   *  path the user is told. */
  async mentionPerson(handle: string): Promise<boolean> {
    const [row] = mentionRowsOf(openableApps(this.state));
    if (row === undefined) {
      this.toast(NO_MENTION_APP_REASON);
      return false;
    }
    return this.launchPinnedFirst(row.app.name, row.launchPath.id, mentionParams(row.launchPath, `@${handle} `));
  }

  /** A click on the agent's tray entry (the multiplayer spec, section 6.2): the avatar's pinned window on the
   *  active desktop is put on screen on whatever chat it holds, never put away; with no such window the main chat
   *  opens, through the primary text action with nothing to send. Refused while viewing somebody else's desktop,
   *  whose pinned window is theirs. False when refused or when nothing opened. */
  async openAgentChat(): Promise<boolean> {
    if (this.refuseWhileViewing("show the agent's chat")) return false;
    const pinned = avatarPinnedEntryOf(this.state);
    if (pinned === null) {
      const [primary] = freeTextRowsOf(openableApps(this.state));
      if (primary === undefined) {
        this.toast(NO_TEXT_APP_REASON);
        return false;
      }
      return this.runFreeText(primary.app.name, primary.launchPath.id, "");
    }
    this.showWindow(pinned.window.id);
    return true;
  }

  /** A window's "Chat about this app" (the multiplayer spec, section 9.2): the window's app is named to the first
   *  launch path of the machine that is about an app, whose page is put on screen by the show rule and laid out
   *  beside the window; with no such launch path the user is told. False when nothing was shown. */
  async openAppChat(windowId: string): Promise<boolean> {
    if (this.refuseWhileViewing("open the chat about an app")) return false;
    const found = findWindow(this.state, windowId);
    const about = found === null ? undefined : appByName(this.state, found.window.app);
    if (found === null || about === undefined) return false;
    const launch = appChatLaunchOf(openableApps(this.state));
    if (launch === null) {
      this.toast(NO_APP_CHAT_REASON);
      return false;
    }
    const params = appChatParams(launch.launchPath, about);
    const shown = await this.launchAt(launch.app.name, launch.launchPath.id, params, {
      kind: "show",
      besideWindowId: windowId,
    });
    return shown !== null;
  }

  private async applyDeepLink(link: DeepLink): Promise<void> {
    if (link.open !== null) {
      if (appByName(this.state, link.open.app) === undefined)
        console.warn(`[si] deep link ignored: no app ${link.open.app}`);
      else await this.openWindowAt(link.open.app, link.open.path, "focus");
    }
    if (link.launch !== null) {
      const app = appByName(this.state, link.launch.app);
      const launchPath = app === undefined ? null : launchPathOf(app, link.launch.launch);
      if (app === undefined || launchPath === null) {
        console.warn(`[si] deep link ignored: no launch path ${link.launch.app}:${link.launch.launch}`);
      } else {
        await this.launchAt(app.name, launchPath.id, {}, { kind: "new" });
      }
    }
  }

  /** Tell the shell this window moved the client onto the desktop it is on, leaving ``previousDesktop`` ("" when it
   *  left none). The report names the newest revision the window heard: a move written since by anything but this
   *  page wins over the report, and the window follows that move's news when it arrives. */
  private reportMove(previousDesktop: string): void {
    const active = this.reportedDesktopId();
    if (active === null) return;
    this.deps.socket.reportClientState({
      activeDesktop: active,
      previousDesktop,
      reportId: this.reportIds.mint(),
      isFollowing: false,
      pageId: this.pageId,
      revision: this.desktopRevisionHeard,
    });
  }

  /** Tell the shell this window followed the client's stored desktop, which registers it there and moves nothing. */
  private reportFollowedDesktop(): void {
    const active = this.reportedDesktopId();
    if (active === null) return;
    this.deps.socket.reportClientState({
      activeDesktop: active,
      previousDesktop: "",
      reportId: null,
      isFollowing: true,
      pageId: this.pageId,
      revision: null,
    });
  }

  /** The desktop this window reports as its own, null when it reports none. */
  private reportedDesktopId(): string | null {
    // A solo shell sits on its window's desktop without moving the client there: the client's active desktop
    // is its main window's.
    if (this.soloWindowId !== null) return null;
    return this.state.activeDesktopId;
  }

  /** Take note of a revision of the client's stored desktop; answers whether it is newer than any heard before. */
  private hearDesktopRevision(revision: number): boolean {
    if (revision <= this.desktopRevisionHeard) return false;
    this.desktopRevisionHeard = revision;
    return true;
  }

  private takeDesktops(desktops: readonly Desktop[]): void {
    const previous = this.state.activeDesktopId;
    const wasViewing = this.viewedDesktop() !== null;
    this.desktopsRevision += 1;
    this.dispatch({ type: "desktops_updated", desktops });
    // A window still on no desktop (there was none) gets onto one once a push brings
    // some. The inventory is read first, for this client's record and history, which a push does not carry.
    if (
      this.state.activeDesktopId === null &&
      desktops.length > 0 &&
      this.isLandingProvisional &&
      this.inventoryRefresh === null
    ) {
      void this.refreshInventory();
    }
    if (this.state.activeDesktopId === previous) return;
    // The active desktop was deleted and the reducer landed on the fallback (the first desktop listed).
    this.cancelGesture();
    if (wasViewing) void this.landAfterViewedDesktopDeleted();
    else this.landOnFallback();
  }

  /** The window reports the reducer's landing as a move, as the page's own landing does, so the client's record
   *  names the desktop the user now sees. */
  private landOnFallback(): void {
    this.reportMove("");
    void this.refetchLayout();
  }

  /** The viewed desktop was deleted under this window (the multiplayer spec, section 8.3): the first desktop
   *  listed, where the reducer landed, is as likely somebody else's, so the window lands on the way back when it
   *  still exists, else on the viewer's first own desktop, else, for a visitor with no desktop of their own, on
   *  the one the shell seeds when they arrive again. The overview, the letterbox, and the way back are cleared
   *  with the viewing. */
  private async landAfterViewedDesktopDeleted(): Promise<void> {
    this.closeOverview();
    this.viewedViewport = null;
    const target = await this.wayBackOrOwnDesktop();
    if (target === null || target === this.state.activeDesktopId) this.landOnFallback();
    else await this.switchDesktop(target, "landing");
  }

  /** Where a window stops viewing lands: the desktop it left for the viewed one when it still exists, else the
   *  viewer's first own desktop, else the desktop the shell seeds for a visitor with none when they arrive again;
   *  null when there is nowhere to go. The way back is forgotten either way. */
  private async wayBackOrOwnDesktop(): Promise<string | null> {
    const back = this.returnDesktopId;
    this.returnDesktopId = null;
    if (back !== null && desktopById(this.state, back) !== null) return back;
    return this.ownDesktops()[0]?.id ?? (await this.arriveAgain());
  }

  /** Arrive as the page did at its start: the shell seeds a desktop for a visitor who has none (contracts.md section
   *  5.5) and says where the client lands; null when it could not. */
  private async arriveAgain(): Promise<string | null> {
    let arrival: ClientArrival;
    try {
      arrival = await this.deps.api.arrive();
    } catch (error) {
      console.warn("[si] the shell could not settle where this client lands", error);
      return null;
    }
    if (arrival.created_desktop !== null) this.takeDesktop(arrival.created_desktop);
    this.replacedDesktop = replacedDesktopOf(arrival);
    return arrival.desktop_id;
  }

  private takePlacementsUpdated(event: PlacementsUpdatedEvent): void {
    if (event.desktopId !== this.state.activeDesktopId) return;
    if (event.clientId !== this.deps.clientId) {
      // Another client's layout is normally not this window's business; while this window is viewing the
      // desktop, the owner's saves are exactly what it shows, so any client's save of it refreshes the view.
      if (this.viewedDesktop() !== null) void this.refetchLayout();
      return;
    }
    if (this.saveIds.isOwn(event.saveId)) return;
    void this.refetchLayout();
  }

  /** Follow the client's stored desktop when it moved, unless the news is stale: a revision no newer than one this
   *  window heard was overtaken by a later move on its way here, and the echo of a switch this window reported and
   *  has replaced since with another is followed by the later one's own echo. */
  private takeActiveDesktopChanged(event: ActiveDesktopChangedEvent): void {
    // Every client's move is news for the tray's rings; only this client's moves this window.
    this.clientDesktopsHeard.set(event.clientId, event.desktopId);
    if (event.clientId !== this.deps.clientId) {
      // A client the last read did not list connected since: read again, so whose it is is known.
      if (this.clients.some((client) => client.id === event.clientId)) this.deps.redraw();
      else void this.refreshClients();
      return;
    }
    if (!this.hearDesktopRevision(event.revision)) return;
    if (event.reportId !== null && this.reportIds.isSuperseded(event.reportId)) return;
    // News naming the desktop shown still goes to switchDesktop: an earlier follow waiting on a save has yet to move
    // the window, and switchDesktop compares against the desktop only once that save is done.
    // A solo shell stays on its window's desktop whatever the client's main window switches to.
    if (this.soloWindowId !== null) return;
    void this.switchDesktop(event.desktopId, "follow");
  }

  private takeClientEntriesChanged(event: ClientEntriesChangedEvent): void {
    if (event.clientId !== this.deps.clientId) return;
    this.entryPushes += 1;
    this.dispatch({ type: "entries_updated", entries: event.entries });
  }

  /** This client's entries as its fetched record carries them, unless a push landed while the records were
   *  read: the push is newer than the answer. */
  private takeFetchedEntries(own: ClientRecord | undefined, entryPushesBefore: number): void {
    if (own === undefined || this.entryPushes !== entryPushesBefore) return;
    this.dispatch({ type: "entries_updated", entries: own.entries });
  }

  /** The workspace's design and the fallback, from the catalog; a read that fails leaves the initial ones, and
   *  a selection pushed while the catalog was read stands over the catalog's older answer. */
  private async loadAvatarSelection(): Promise<void> {
    const pushesBefore = this.avatarSelectionPushes;
    try {
      const catalog = await this.deps.api.fetchAvatars();
      const design = this.avatarSelectionPushes === pushesBefore ? catalog.selected : this.state.avatar.design;
      this.dispatch({ type: "avatar_selection_updated", design, defaultDesign: catalog.default });
    } catch (error) {
      console.warn("[si] could not read the avatar designs", error);
    }
  }

  /** The designs on offer, read anew on every call so one an agent registered meanwhile is listed. */
  async fetchAvatarDesigns(): Promise<readonly AvatarDesign[]> {
    return (await this.deps.api.fetchAvatars()).designs;
  }

  /** Hand ``text`` to the pinned window that takes a draft (plan section 4.7): its app's draft launch path runs
   *  into this client's view of that window with the text as the draft param, and the window is restored and
   *  raised; the app drafts the text into a composer and the page reports where it landed. False when no pinned
   *  app on this desktop takes one, or the launch was refused. A text that is not about the window's page
   *  (``isAboutPage`` false) is sent without it, so the app drafts it where such a text goes (the chat app: its
   *  main chat) rather than into what the window shows. */
  async draftIntoPinnedWindow(
    text: string,
    isAboutPage = true,
    purpose: DraftPurpose = "page-draft",
    report?: FailureReport,
  ): Promise<boolean> {
    const target = draftTargetOf(this.state);
    if (target === null) return false;
    const name = this.displayNameOf(target.window.app);
    const whatFailed = draftWhatFailed(purpose, name);
    const launched = await this.launchAt(
      target.window.app,
      target.launchPath.id,
      freeTextParams(target.launchPath, text),
      { kind: "window", windowId: target.window.id, sendsWindowPath: isAboutPage },
      { whatFailed, report, retry: () => void this.draftIntoPinnedWindow(text, isAboutPage, purpose) },
    );
    // A refused draft leaves the window where it was: nothing in it changed.
    if (launched === null) return false;
    this.restoreWindow(target.window.id);
    return true;
  }

  /** A message this page received, from the Imbue Studio chrome (``senderApp`` null) or from the frame of an app's
   *  page (``senderApp`` that app): the shell is asked, once, to deliver it with this client's id to the apps
   *  registered for its type (contracts.md section 5.6); the apps decide what it means. When it did not reach
   *  every app, the user is told why in the relay's words. Answers whether it was relayed and reached every app.
   *
   *  A chrome message is relayed only when an app registered for its type, and never from a preview shell (whose
   *  backend refuses the relay: the apps it names are the live ones) or a solo shell (whose client is the main
   *  window's, which relays the chrome's messages itself). An app's message is always relayed, from a solo shell
   *  too: what it shows lands on this client's desktop, in the main window (or stays in its own window when it is
   *  popped out), and when the main window is closed the user is told to reopen it. */
  async relayEmbedderMessage(message: EmbedderMessage, senderApp: string | null): Promise<boolean> {
    const isFromEmbedder = senderApp === null;
    if (
      isFromEmbedder &&
      (isPreviewShell() || this.soloWindowId !== null || !isEmbedderMessageHandled(this.state, message.type))
    ) {
      return false;
    }
    return this.deliverMessage(message, senderApp ?? EMBEDDER_SENDER);
  }

  /** Ask the shell to deliver ``message`` to the apps registered for its type, telling the user why when it did not
   *  reach every one, or when a page it showed waits for a desktop window; answers whether it reached every app. */
  private async deliverMessage(message: EmbedderMessage, sender: string): Promise<boolean> {
    let relay: MessageRelay;
    try {
      relay = await this.relayMessage(message, sender, false);
    } catch (error) {
      const refusing = undeliveredAppOf(error);
      const app = refusing === null ? undefined : appByName(this.state, refusing);
      this.toastFailure(this.relayWhatFailed(message.type, error), error, { isLasting: false, app, isAboutApp: true });
      return false;
    }
    if (relay.deliveries.some((delivery) => delivery.has_no_desktop_window)) {
      this.toast(SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE);
    }
    return true;
  }

  /** Report what this client's person did with an onboarding surface (the tour, or what a page said of the
   *  checklist or Getting Started) for the shell's activity log. The log's onboarding events are the owner's, in the
   *  live workspace: a visitor's page and a preview shell report nothing. Best-effort: a report that does not go
   *  through is a console warning and nothing else. */
  reportOnboardingActivity(activity: OnboardingActivity): void {
    if (isPreviewShell() || getOwnIdentity()?.owner === false) return;
    this.deps.api.reportOnboardingActivity(this.deps.clientId, activity).catch((error: unknown) => {
      console.warn(`[si] could not report ${activity.kind}`, error);
    });
  }

  /** What a relayed message that did not reach every app was for, by its type: a file to open, a link (named with
   *  the app that did not take it), a chat to show, or anything else. */
  private relayWhatFailed(type: string, error: unknown): string {
    if (type === OPEN_FILE_MESSAGE) return "Couldn't open that file";
    if (type === FOCUS_CHAT_MESSAGE_TYPE) return "Couldn't show that chat";
    if (!type.startsWith(OPEN_MESSAGE_PREFIX)) return "Couldn't do that";
    const app = undeliveredAppOf(error);
    return app === null ? "Couldn't open this link" : `${this.displayNameOf(app)} couldn't open this link`;
  }

  /** The relay itself; throws with the shell's detail when the message did not reach every app. An app that takes
   *  the message may have the shell raise a window, which the shell does over the stored layout: a gesture still
   *  waiting in the debounce (the raise of the window whose page was clicked) goes into the file first, or the
   *  shell raises over a stack that already has that window on top, changes nothing, and the gesture then puts
   *  the clicked window back in front of the one the message was for. */
  private async relayMessage(
    message: EmbedderMessage,
    sender: string,
    isAppStartedFirst: boolean,
  ): Promise<MessageRelay> {
    const { type, ...payload } = message;
    await this.flushPendingSave();
    return this.deps.api.relayEmbedderMessage(type, this.deps.clientId, payload, sender, isAppStartedFirst);
  }

  /** Send the apps registered for ``type`` a message of the shell's own. The shell puts what a ``show`` handler shows
   *  for it on this client's screen as it does any window it opens or raises for this client (a new one where its
   *  app says its windows first open, on top), so this places nothing itself. The shell names no app: whichever
   *  registered the type takes the message. Nothing happens when none did, in a preview shell (whose backend refuses
   *  the relay), or in a solo shell (which leaves the desktop's arrangement to the client's main window). Nobody
   *  asked for the page by hand, so a relay that fails is logged and the user is told nothing, and the shell starts
   *  an app that is stopped before it shows the page: with no click waiting on an answer, the window can wait for
   *  the app instead of coming up on its loading page. For the same reason the page layer leaves the keyboard with
   *  whatever holds it as the window comes in front, so somebody typing keeps typing. */
  async showRegisteredPage(type: string): Promise<void> {
    if (isPreviewShell() || this.soloWindowId !== null || !isEmbedderMessageHandled(this.state, type)) return;
    const relay = this.relayMessage({ type }, SHELL_SENDER, true);
    this.pageDriver?.leaveKeyboardWhileShowing(appsShowingMessage(this.state, type), relay.then(shownWindowIds));
    try {
      await relay;
    } catch (error) {
      console.warn(`[si] could not show the page registered for ${type}`, error);
    }
  }

  /** The page of a window whose app declares ``fits_content_height`` said how tall its content is, in pixels, at
   *  ``width``, the width it measured that at (``shell:content-height``): the window is drawn that tall plus its
   *  chrome. A new height at the width the page measured the last one at is its content changing, which lets go a
   *  height a person set; a new height at a new width is the same content rewrapped, as the window's width changed
   *  or a scrollbar came or went, and leaves it. */
  noteContentHeight(windowId: string, height: number, width: number): void {
    if (!windowSettingsOf(this.state, windowId).fits_content_height) return;
    const said = this.contentSizeByWindowId.get(windowId);
    if (said !== undefined && said.width === width) {
      if (said.height === height) return;
      this.heightsSetByHand.delete(windowId);
    }
    this.contentSizeByWindowId.set(windowId, { width, height });
    this.notifyListeners();
  }

  /** How much taller than its content area a fitted window's chrome is drawn, in whole pixels: its title bar, and
   *  any frame a theme draws around the window. The page layer measures it after every redraw, so only a change
   *  redraws, or each redraw would set off another. */
  noteWindowChromeHeight(windowId: string, chromeHeight: number): void {
    if (this.chromeHeightByWindowId.get(windowId) === chromeHeight) return;
    this.chromeHeightByWindowId.set(windowId, chromeHeight);
    this.notifyListeners();
  }

  private keepHeightSetByHand(windowId: string): void {
    if (windowSettingsOf(this.state, windowId).fits_content_height) this.heightsSetByHand.add(windowId);
  }

  private forgetClosedWindowHeights(): void {
    const windowIds = new Set([
      ...this.contentSizeByWindowId.keys(),
      ...this.chromeHeightByWindowId.keys(),
      ...this.heightsSetByHand,
    ]);
    for (const windowId of windowIds) {
      if (findWindow(this.state, windowId) !== null) continue;
      this.contentSizeByWindowId.delete(windowId);
      this.chromeHeightByWindowId.delete(windowId);
      this.heightsSetByHand.delete(windowId);
    }
  }

  /** Open a link where it belongs in this workspace: a file in Files (``open:file``), a local URL on an
   *  app's ``<label>.localhost`` (or ``<name>.localhost``) host, or else at its registered backend port, as that app's
   *  window at its path, any other local URL in the workspace's browser
   *  (``open:url``), one of this workspace's app addresses (on its share domain too) as that app's window at its
   *  path, an external link in the app registered for its kind (``open:web``, ``open:mailto``, ``open:<scheme>``) or else
   *  outside the workspace. Another workspace's address is refused with a notice.
   *  ``workspaceHost`` is this page's own host, which says which workspace it is; ``senderApp`` is the app whose page
   *  asked, or null for the Imbue Studio chrome, and names the message it sends. */
  async openLink(url: string, workspaceHost: string, senderApp: string | null): Promise<void> {
    const target = classifyLink(url, workspaceHost, shareDomainOf(this.state.apps));
    switch (target.kind) {
      case "file":
        await this.deliverMessage({ type: OPEN_FILE_MESSAGE, path: target.path }, senderApp ?? EMBEDDER_SENDER);
        return;
      case "local-url": {
        const apps = openableApps(this.state);
        const appWindow = windowAtLocalAppHost(apps, target.url) ?? windowAtBackendUrl(apps, target.url);
        if (appWindow !== null) {
          await this.openAppLink(appWindow.app, appWindow.path);
          return;
        }
        await this.deliverMessage({ type: OPEN_URL_MESSAGE, url: target.url }, senderApp ?? EMBEDDER_SENDER);
        return;
      }
      case "app-address": {
        const app = openableApps(this.state).find((candidate) => labelForApp(candidate) === target.label);
        if (app === undefined) {
          this.toast(`Nothing in this workspace is at ${target.url}`);
          return;
        }
        await this.openAppLink(app, target.path);
        return;
      }
      case "other-workspace":
        this.toast(OTHER_WORKSPACE_LINK_NOTICE);
        return;
      case "unroutable":
        this.toast(`Nothing in this workspace is at ${url}`);
        return;
      case "external":
        await this.openExternalLink(target.url, senderApp);
        return;
    }
  }

  /** An external link goes to the app registered for its kind; with none, it opens outside the workspace at once,
   *  still inside the click that asked for it (a browser opens a new tab only then): through the Imbue Studio chrome
   *  when it said it opens that kind of link, else as a popup; a custom-scheme link facing an older chrome, which
   *  shows that popup as an empty window, opens from this page instead. One the
   *  chrome handed over (``senderApp`` null) goes back to it however early: a chrome that hands a link over opens it
   *  too, and opening it here would only send it back again. */
  private async openExternalLink(url: string, senderApp: string | null): Promise<void> {
    const type = externalLinkMessageType(url);
    const capabilities = this.outsideLinkCapabilities;
    const isCustomScheme = isCustomSchemeLink(url);
    const doesEmbedderOpen =
      capabilities.opensExternalLinks && (capabilities.opensCustomSchemeLinks || !isCustomScheme);
    if (isEmbedderMessageHandled(this.state, type)) {
      await this.deliverMessage({ type, url }, senderApp ?? EMBEDDER_SENDER);
    } else if (doesEmbedderOpen || senderApp === null) {
      this.outsideLinks.openInEmbedder(url);
    } else if (isCustomScheme && capabilities.opensExternalLinks) {
      this.outsideLinks.launchInSystemApp(url);
    } else {
      this.outsideLinks.openInBrowser(url);
    }
  }

  /** A link to a page of ``app``. One at the app's pin page in a state of its own (a chat at ``/?chat=<id>``) goes
   *  through the shell's ``show``, which raises a window already there, or points the app's window on that page or
   *  its pinned window at it, rather than opening another; any other page is focused or opened. */
  private async openAppLink(app: AppRecord, path: string): Promise<void> {
    const pinPage = pinPageOfLink(app, path);
    if (pinPage === null) {
      await this.focusOrOpenWindowAt(app.name, path);
      return;
    }
    await this.showAppPage(app.name, path, [pinPage]);
  }

  /** Put a page of ``app`` on this client's screen through the shell's ``show``: a window already there is raised,
   *  else the app's window on one of the ``repoint`` pages (or its pinned window) is pointed at it, else one opens. */
  async showAppPage(app: string, path: string, repoint: readonly string[]): Promise<void> {
    const known = appByName(this.state, app);
    await this.flushPendingSave();
    let outcome: PageShowOutcome;
    try {
      outcome = await this.deps.api.showPage(this.deps.clientId, { app, path, repoint });
    } catch (error) {
      this.toastFailure(`${this.displayNameOf(app)} couldn't be opened`, error, {
        isLasting: false,
        app: known,
        isOpen: true,
        isAboutApp: true,
        retry: () => void this.showAppPage(app, path, repoint),
      });
      return;
    }
    if (outcome.hasNoDesktopWindow) this.toast(SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE);
  }

  /** Open a window of ``app`` at ``path``, raising one already there. A window there that this client has popped out
   *  is raised in its own window, as an agent's ``open`` raises it, rather than pulled back onto the desktop: the
   *  windows route's raise would bring it back, and its own window would close. */
  private async focusOrOpenWindowAt(app: string, path: string): Promise<void> {
    const desktopId = this.openingDesktopId();
    const found = this.isPhoneLayout()
      ? undefined
      : this.state.desktops
          .find((desktop) => desktop.id === desktopId)
          ?.windows.find((window) => window.app === app && window.path === path);
    if (found !== undefined && placementOf(this.state.layout, found.id).is_detached) {
      this.showDetachedWindow(found.id);
      return;
    }
    await this.openWindowAt(app, path, "focus");
  }

  /** Point this client's view of a window at ``path``, the way an agent's ``navigate`` does: the location is
   *  written through the shell and the answer applied as a load rather than as the page's own report, so the
   *  following step moves the page there (a page's own report is the one thing the following never bounces back,
   *  and applying it that way would leave the page where it was). False when the shell refused. */
  async navigateOwnWindow(windowId: string, path: string): Promise<boolean> {
    if (this.refuseWhileViewing("move a window to a page")) return false;
    const found = findWindow(this.state, windowId);
    if (found === null) return false;
    const title = effectiveWindowTitle(this.state, found.window, appByName(this.state, found.window.app));
    let reported: WindowRecord;
    try {
      reported = await this.deps.api.reportWindowLocation(found.desktop.id, windowId, this.deps.clientId, path, title);
    } catch (error) {
      // Lasting: the page moved its own window, so nothing the user pressed retries it.
      this.toastFailure("This window couldn't be moved", error, { isLasting: true });
      return false;
    }
    this.applyOwnNavigation(found, reported);
    return true;
  }

  /** Take the window the shell answered a navigation of this client's own with, as a load the pages follow. */
  private applyOwnNavigation(found: { desktop: Desktop; window: WindowRecord }, reported: WindowRecord): void {
    // Marked only once the answer is applied, for the one follow that application triggers: set any earlier, a
    // refusal or a broadcast landing meanwhile would leave the mark to lift the guard for some other follow.
    if (found.window.scope === "independent") {
      if (found.desktop.id !== this.state.activeDesktopId) return;
      this.ownNavigation = { windowId: found.window.id, path: reported.path };
      this.layoutLoadsRevision += 1;
      this.dispatch({
        type: "window_paths_loaded",
        desktopId: found.desktop.id,
        windowPaths: {
          ...this.state.layout.window_paths,
          [found.window.id]: { path: reported.path, title: reported.title },
        },
      });
      return;
    }
    this.ownNavigation = { windowId: found.window.id, path: reported.path };
    this.desktopsRevision += 1;
    this.dispatch({ type: "window_location_reported", desktopId: found.desktop.id, window: reported });
  }

  /** The navigation this client asked for itself since the pages last followed, handed over once. */
  takeOwnNavigation(): OwnNavigation | null {
    const own = this.ownNavigation;
    this.ownNavigation = null;
    return own;
  }

  /** Choose the workspace's avatar design; every window (this one included) follows the shell's broadcast. */
  async selectAvatar(design: string): Promise<void> {
    try {
      await this.deps.api.selectAvatar(design);
    } catch (error) {
      this.toastFailure("Couldn't change the avatar", error, {
        isLasting: false,
        retry: () => void this.selectAvatar(design),
      });
    }
  }

  /** Write how this client shows a pinned entry (its mode, style, and floating position). Applied at once, so a
   *  released drag lands where it was dropped rather than at the old spot until the shell answers. A push that
   *  lands while the shell answers is its newer word (the shell announces every write, this one included, before
   *  answering it) and stands: without one, the record the shell answers is taken, and a refusal puts that
   *  entry's old presentation back (another entry written meanwhile is not undone with it). */
  async setEntryPresentation(app: string, presentation: EntryPresentation): Promise<void> {
    const previous = this.state.entries[app];
    const entryPushesBefore = this.entryPushes;
    this.dispatch({ type: "entries_updated", entries: { ...this.state.entries, [app]: presentation } });
    try {
      const record = await this.deps.api.setEntryPresentation(this.deps.clientId, app, presentation);
      if (this.entryPushes !== entryPushesBefore) return;
      this.dispatch({ type: "entries_updated", entries: record.entries });
    } catch (error) {
      const asked = { isLasting: false, retry: () => void this.setEntryPresentation(app, presentation) };
      const whatFailed = `Couldn't change how ${this.displayNameOf(app)} shows in the taskbar`;
      // A push that landed meanwhile is the shell's newer word, and stands.
      if (this.entryPushes !== entryPushesBefore) {
        this.toastFailure(whatFailed, error, asked);
        return;
      }
      const others = Object.fromEntries(Object.entries(this.state.entries).filter(([name]) => name !== app));
      this.dispatch({
        type: "entries_updated",
        entries: previous === undefined ? others : { ...others, [app]: previous },
      });
      this.toastFailure(`${whatFailed}, so it's back as it was`, error, asked);
    }
  }

  /** The presentation a write of one field starts from: the entry's current look. */
  private presentationOf(app: string): EntryPresentation | null {
    const window = pinnedWindowOf(this.state, app);
    if (window === null) return null;
    const look = entryLook(this.state, window, appByName(this.state, app));
    if (look === null) return null;
    return { mode: look.mode, style: look.style, position: look.position, is_window_shown: look.isWindowShown };
  }

  /** Whether this client lists a pinned window in its taskbar, or hid its entry by closing it. */
  private isPinnedEntryShown(windowId: string): boolean {
    const window = findWindow(this.state, windowId)?.window;
    if (window === undefined) return true;
    const look = entryLook(this.state, window, appByName(this.state, window.app));
    return look === null || look.isWindowShown;
  }

  /** Write whether this client lists a pinned window in its taskbar. */
  private setPinnedEntryShown(windowId: string, isShown: boolean): void {
    const app = findWindow(this.state, windowId)?.window.app;
    if (app === undefined) return;
    const current = this.presentationOf(app);
    if (current === null || current.is_window_shown === isShown) return;
    void this.setEntryPresentation(app, { ...current, is_window_shown: isShown });
  }

  setEntryMode(app: string, mode: EntryMode): Promise<void> {
    const current = this.presentationOf(app);
    return current === null ? Promise.resolve() : this.setEntryPresentation(app, { ...current, mode });
  }

  /** Where a floating entry's box is right now, in backdrop pixels: the drag's rectangle while one moves it,
   *  else its stored position (the default corner when it has none), clamped into the backdrop. */
  renderedFloatingEntryRect(app: string, position: FloatingPosition | null): PixelRect {
    const gesture = this.gesture;
    if (gesture !== null && gesture.kind === "floating-entry" && gesture.app === app) return gesture.currentRect;
    return floatingEntryRect(
      position ?? defaultFloatingPosition(this.backdrop, this.metrics),
      this.backdrop,
      this.metrics,
    );
  }

  handleLayoutOp(event: LayoutOpEvent): void {
    switch (event.op) {
      case "refresh": {
        const windowId = event.args.window;
        const appName = event.args.app;
        if (typeof windowId === "string" && windowId !== "") this.pageDriver?.reload(windowId);
        else if (typeof appName === "string" && appName !== "") this.pageDriver?.reloadApp(appName);
        return;
      }
      case "reload_system_interface":
        this.deps.reloadInterface();
        return;
      case "show":
      case "open":
      case "focus": {
        // An op that put a window on this client's screen. A phone shows it; a desktop has it placed already, and
        // acts only on a pulled-out window the shell left out, whose desktop window it raises as the taskbar's
        // "Show" does. The main window's page asks for any window; a solo page asks for its own, so the raise works
        // with the main window closed (the chrome raises an existing desktop window on the ask, whoever sends it).
        const windowId = event.args.window;
        if (typeof windowId !== "string" || windowId === "") return;
        const isDetachedShow = event.op === "show" && event.args.is_detached === true;
        if (this.soloWindowId !== null) {
          if (isDetachedShow && windowId === this.soloWindowId) this.showDetachedWindow(windowId);
        } else if (this.isPhoneLayout()) this.showOnPhoneWhenKnown(windowId);
        else if (isDetachedShow) this.showDetachedWindow(windowId);
        return;
      }
    }
  }

  /** Switch this window onto ``desktopId``: flush the outgoing layout's pending save, tell the shell,
   *  and fetch the incoming layout. The user's switch moves the client and names the desktop it left; the
   *  bootstrap's landing moves it naming none; a follow of the stored desktop moves nothing. */
  async switchDesktop(desktopId: string, cause: SwitchCause = "user"): Promise<void> {
    // The desktop left is read after the save: an earlier switch waiting on the same save moves the window first.
    await this.flushPendingSave();
    const previous = this.state.activeDesktopId;
    if (previous === desktopId) return;
    this.cancelGesture();
    this.closeOverview();
    this.rememberReturnDesktop(previous, desktopId);
    // The size the desktop left was arranged in says nothing about the next one; its own read brings its own.
    this.viewedViewport = null;
    this.dispatch({ type: "desktop_activated", desktopId });
    switch (cause) {
      case "user":
        this.reportMove(previous ?? "");
        break;
      case "landing":
        this.reportMove("");
        // Where a phone lands needs the desktop, not its layout, so a window other than the pinned chat (which is
        // mounted with the desktop anyway) starts loading without waiting on the layout read.
        this.landPhone();
        break;
      case "follow":
        this.reportFollowedDesktop();
        break;
    }
    await this.refetchLayout();
  }

  /** Where a switch leaves the way back (the multiplayer spec, section 8.3): a switch onto one of the viewer's own
   *  desktops ends any viewing, and a switch off one of their own onto somebody else's remembers it. */
  private rememberReturnDesktop(previous: string | null, next: string): void {
    const target = desktopById(this.state, next);
    if (target === null || this.isOwnDesktop(target)) {
      this.returnDesktopId = null;
      return;
    }
    const from = previous === null ? null : desktopById(this.state, previous);
    if (from !== null && this.isOwnDesktop(from)) this.returnDesktopId = previous;
  }

  /** Create a desktop and switch to it; the shell seeds it and makes it the viewer's own. */
  async createDesktop(name: string): Promise<void> {
    try {
      const created = await this.deps.api.createDesktop(name);
      // The broadcast may have landed first: upsert rather than append.
      this.takeDesktop(created);
      await this.switchDesktop(created.id);
    } catch (error) {
      this.toastFailure("Couldn't create a new desktop", error, {
        isLasting: false,
        retry: () => void this.createDesktop(name),
      });
    }
  }

  /** Create a desktop named the first free "Desktop N" (the overview's plus, the backdrop menu, the card). */
  createNextDesktop(): Promise<void> {
    return this.createDesktop(nextDesktopName(this.state.desktops));
  }

  async renameDesktop(desktopId: string, name: string): Promise<void> {
    try {
      this.takeDesktop(await this.deps.api.renameDesktop(desktopId, name));
    } catch (error) {
      this.toastFailure("This desktop couldn't be renamed", error, {
        isLasting: false,
        retry: () => void this.renameDesktop(desktopId, name),
      });
    }
  }

  /** Put the viewer's own desktops in ``desktopIds``' order (every one of theirs, once); the shell's answer, every
   *  desktop in its new order, is taken whole. */
  async reorderDesktops(desktopIds: readonly string[]): Promise<void> {
    try {
      this.dispatch({ type: "desktops_updated", desktops: await this.deps.api.reorderDesktops(desktopIds) });
    } catch (error) {
      this.toastFailure("Your desktops couldn't be reordered", error, {
        isLasting: false,
        retry: () => void this.reorderDesktops(desktopIds),
      });
    }
  }

  /** This user's deleted desktop and the one seeded in its place, while the notice about them is still owed. */
  getReplacedDesktop(): ReplacedDesktop | null {
    return this.replacedDesktop;
  }

  dismissReplacedDesktopNotice(): void {
    this.replacedDesktop = null;
    this.redraw();
  }

  async setDesktopWallpaper(desktopId: string, wallpaper: Wallpaper | null): Promise<void> {
    if (this.refuseWhileViewing("change the wallpaper")) return;
    this.takeDesktop(await this.deps.api.setDesktopWallpaper(desktopId, wallpaper));
  }

  /** The theme a desktop wears by its own choice; null wears the workspace's default. */
  async setDesktopTheme(desktopId: string, theme: string | null): Promise<void> {
    if (this.refuseWhileViewing("change the theme")) return;
    this.takeDesktop(await this.deps.api.setDesktopTheme(desktopId, theme));
  }

  /** The workspace's default theme; null wears the standard one. Every window hears the new catalog over the
   *  socket; this one takes the new default at once, so it shows even while the socket is down. With no catalog
   *  read yet there is nothing to put the default in, so the catalog is read again. */
  async setDefaultTheme(theme: string | null): Promise<void> {
    await this.deps.api.setDefaultTheme(theme);
    if (!this.hasThemeCatalog) {
      await this.loadThemes();
      return;
    }
    this.themeCatalogChanges += 1;
    this.takeThemeCatalog({ ...this.themeCatalog, default: theme });
  }

  /** Read the workspace's themes again. */
  async loadThemes(): Promise<void> {
    if (this.themeReadRetryTimer !== null) clearTimeout(this.themeReadRetryTimer);
    this.themeReadRetryTimer = null;
    const change = ++this.themeCatalogChanges;
    try {
      const catalog = await this.deps.api.fetchThemes();
      this.themeReadBackoff.reset();
      if (change === this.themeCatalogChanges) this.takeThemeCatalog(catalog);
    } catch (error) {
      console.warn("[si] could not read the themes", error);
      if (!this.hasThemeCatalog && change === this.themeCatalogChanges) {
        this.themeReadFailure = failureSentence(describeRequestFailure(error, "read"), THEMES_NOT_LOADED, {
          retry: "button",
        });
        this.redraw();
        this.themeReadRetryTimer = setTimeout(() => {
          this.themeReadRetryTimer = null;
          if (!this.hasThemeCatalog) void this.loadThemes();
        }, this.themeReadBackoff.nextDelay());
      }
    }
  }

  /** The theme chooser's Try again: the catalog read again now, its failure set aside while the read is out. */
  readThemesAgain(): void {
    this.themeReadFailure = null;
    this.redraw();
    void this.loadThemes();
  }

  /** Why the workspace's themes could not be read, while none have been; null otherwise. */
  getThemeReadFailure(): ShownFailure | null {
    return this.themeReadFailure;
  }

  private takeThemeCatalog(catalog: ThemeCatalog): void {
    this.themeCatalog = catalog;
    this.hasThemeCatalog = true;
    this.themeReadFailure = null;
    this.redraw();
  }

  /** Whether `shownTheme()` names the theme this client should wear: the catalog has arrived and a desktop is on
   *  screen. Before then it answers the standard look or the default, which is not yet known to be right. */
  isShownThemeKnown(): boolean {
    return this.hasThemeCatalog && activeDesktop(this.state) !== null;
  }

  /** Whether the workspace's themes have been read; until then `getThemeCatalog()` answers an empty catalog. */
  isThemeCatalogKnown(): boolean {
    return this.hasThemeCatalog;
  }

  getThemeCatalog(): ThemeCatalog {
    return this.themeCatalog;
  }

  /** Show a theme choice on a desktop before it is saved: a theme id, or null for the workspace's default. */
  previewDesktopTheme(desktopId: string, choice: string | null): void {
    this.themePreview = { desktopId, choice };
    this.redraw();
  }

  /** Go back to the desktop's saved theme. */
  clearThemePreview(): void {
    if (this.themePreview === null) return;
    this.themePreview = null;
    this.redraw();
  }

  /** The theme this client wears: the active desktop's (or the one previewed on it), resolved through the
   *  workspace's default to an available theme, or the standard look. */
  shownTheme(): ThemeRecord {
    const desktop = activeDesktop(this.state);
    const isPreviewed = desktop !== null && this.themePreview?.desktopId === desktop.id;
    const choice = isPreviewed ? (this.themePreview?.choice ?? null) : (desktop?.theme ?? null);
    return resolveDesktopTheme(this.themeCatalog, choice);
  }

  /** Hear the shown theme whenever it changes: another theme or revision, or a preview put on or taken off; and the
   *  same theme again from each catalog that arrives, so a page whose stylesheet failed can put it back. A listener
   *  hears the current one at once when it is known. */
  onShownThemeChanged(listener: ShownThemeListener): () => void {
    this.shownThemeListeners.add(listener);
    if (this.lastShownTheme !== null) listener(this.lastShownTheme);
    return () => void this.shownThemeListeners.delete(listener);
  }

  private noteShownTheme(): void {
    if (!this.isShownThemeKnown()) return;
    const desktop = activeDesktop(this.state);
    const shown: ShownTheme = {
      record: this.shownTheme(),
      isPreview: desktop !== null && this.themePreview?.desktopId === desktop.id,
    };
    const last = this.lastShownTheme;
    if (last !== null && last.record === shown.record && last.isPreview === shown.isPreview) return;
    this.lastShownTheme = shown;
    for (const listener of this.shownThemeListeners) listener(shown);
  }

  /** The title bar the shown theme draws (workspace-themes plan section 4.3). */
  shownChrome(): ThemeChrome {
    return chromeOf(this.shownTheme());
  }

  /** Delete a desktop; the shell moves this client to the fallback and says so over the socket. A refusal (the
   *  last desktop) is told to the user. */
  async deleteDesktop(desktopId: string): Promise<void> {
    try {
      await this.deps.api.deleteDesktop(desktopId);
    } catch (error) {
      this.toastFailure("This desktop couldn't be deleted", error, {
        isLasting: false,
        retry: () => void this.deleteDesktop(desktopId),
      });
    }
  }

  private takeDesktop(desktop: Desktop): void {
    const desktops = this.state.desktops.some((candidate) => candidate.id === desktop.id)
      ? this.state.desktops.map((candidate) => (candidate.id === desktop.id ? desktop : candidate))
      : [...this.state.desktops, desktop];
    this.dispatch({ type: "desktops_updated", desktops });
  }

  /** Every person's shortcuts as the shell says them, the map of record: the inventory's, and each broadcast's. */
  private takeShortcuts(shortcutsByPerson: ShortcutsByPerson): void {
    this.shortcutsRevision += 1;
    this.dispatch({ type: "shortcuts_updated", shortcutsByPerson });
  }

  /** One person's list as an optimistic write or an edit's answer leaves it; everybody else's stands. */
  private takePersonShortcuts(person: string, shortcuts: readonly DesktopShortcut[]): void {
    this.dispatch({
      type: "shortcuts_updated",
      shortcutsByPerson: withPersonShortcuts(this.state.shortcutsByPerson, person, shortcuts),
    });
  }

  /** Add a launch path to the viewer's own shortcuts at the first free cell in reading order over the current
   *  grid, drawn at once and taken off again if the shell refuses; nothing when it is already there (the shell would
   *  move the shortcut and reset its mode). A refusal takes off only the shortcut drawn here: one a broadcast put
   *  there in the meantime is the shell's and stays.
   *
   *  Like every shortcut edit, the write that draws at once goes to the list the active desktop shows, its owner's,
   *  which on one of the viewer's own desktops is the viewer's own; the shell's answer names the person it edited,
   *  and their list is taken as it answers it. */
  async addShortcut(app: string, launch: string, mode: ShortcutMode): Promise<void> {
    if (this.refuseWhileViewing("add a shortcut")) return;
    const desktop = activeDesktop(this.state);
    if (desktop === null) return;
    if (findShortcut(this.state, desktop, app, launch) !== undefined) return;
    const holder = shortcutHolderOf(desktop);
    const cell = cellForAddedShortcut(this.state, desktop, this.gridDimensions());
    const known = appByName(this.state, app);
    const shortcut: DesktopShortcut = {
      target: { kind: "launch", app, launch },
      mode,
      cell,
      app_display_name: known?.display_name ?? null,
      launch_label: this.launchLabelOf(app, launch) ?? null,
    };
    this.takePersonShortcuts(holder, [...shortcutsOfDesktop(this.state, desktop), shortcut]);
    try {
      const answer = await this.deps.api.setOwnShortcut(shortcut);
      this.takePersonShortcuts(answer.person, answer.shortcuts);
    } catch (error) {
      const now = shortcutsOfPerson(this.state.shortcutsByPerson, holder);
      const isTakenOff = now.includes(shortcut);
      if (isTakenOff) {
        this.takePersonShortcuts(
          holder,
          now.filter((candidate) => candidate !== shortcut),
        );
      }
      const whatFailed = isTakenOff
        ? "Couldn't add this shortcut, so it's been taken off again"
        : "Couldn't add this shortcut";
      this.toastFailure(whatFailed, error, {
        isLasting: false,
        app: known,
        launchLabel: shortcut.launch_label ?? undefined,
        retry: () => void this.addShortcut(app, launch, mode),
      });
    }
  }

  /** Replace one of the viewer's own shortcuts, as the shortcut menu's mode flip does. */
  async setShortcut(shortcut: DesktopShortcut): Promise<void> {
    if (this.refuseWhileViewing("change a shortcut")) return;
    try {
      const answer = await this.deps.api.setOwnShortcut(shortcut);
      this.takePersonShortcuts(answer.person, answer.shortcuts);
    } catch (error) {
      this.toastFailure("Couldn't change this shortcut", error, {
        isLasting: false,
        app: appByName(this.state, shortcut.target.app),
        launchLabel: this.launchLabelOf(shortcut.target.app, shortcut.target.launch),
        retry: () => void this.setShortcut(shortcut),
      });
    }
  }

  /** Drop a dragged shortcut into ``cell``, showing the arrangement the drag drew at once and putting the
   *  cells back if the shell refuses: a drop that waited on the round trip would draw the shortcuts in the
   *  cells they came from meanwhile.
   *
   *  Only the dragged shortcut is named: the shell displaces whatever was in the cell by the same rule and
   *  its answer is what stands. It searches the unbounded plane where the drag searched the grid, so on a
   *  grid with no free cell near the target the shortcut settles where the shell put it rather than
   *  where the drag drew it (contracts.md section 10).
   *
   *  Both writes move the shortcuts of whatever the person's list is by then, rather than restoring a snapshot
   *  taken before the request: a later drop, or a broadcast that landed in between, is someone else's edit
   *  and is not this refusal's to undo. */
  private async dropShortcut(
    app: string,
    launch: string,
    cell: GridCell,
    shown: readonly PlacedShortcut[],
  ): Promise<void> {
    if (this.refuseWhileViewing("move a shortcut")) return;
    const desktop = activeDesktop(this.state);
    if (desktop === null) return;
    const holder = shortcutHolderOf(desktop);
    // What the room made moved, against the cells the shortcuts were already drawn in: a drop that moved
    // nothing (back into the cell it came from) is not worth a round trip, and a cell the placement re-fitted
    // is where that shortcut was drawn all along rather than anything this drag decided.
    const restingCellByKey = new Map(this.restingShortcuts().map((entry) => [placedShortcutKey(entry), entry.cell]));
    const changes = shown.flatMap((entry) => {
      const resting = restingCellByKey.get(placedShortcutKey(entry));
      if (resting === undefined || isSameCell(entry.cell, resting)) return [];
      const target = entry.shortcut.target;
      return [{ app: target.app, launch: target.launch, cell: entry.cell, storedCell: entry.shortcut.cell }];
    });
    if (changes.length === 0) return;
    this.withShortcutCells(holder, changes);
    try {
      const answer = await this.deps.api.moveOwnShortcut(app, launch, cell);
      this.takePersonShortcuts(answer.person, answer.shortcuts);
    } catch (error) {
      this.withShortcutCells(
        holder,
        changes.map((entry) => ({ ...entry, cell: entry.storedCell })),
      );
      this.toastFailure("Couldn't move this shortcut, so it's back where it was", error, {
        isLasting: false,
        retry: () => void this.dropShortcut(app, launch, cell, shown),
      });
    }
  }

  /** The shortcuts ``person``'s desktops show with the named shortcuts' cells rewritten, taken as their list. */
  private withShortcutCells(person: string, cells: readonly ShortcutCellUpdate[]): void {
    this.takePersonShortcuts(
      person,
      shortcutsOfPerson(this.state.shortcutsByPerson, person).map((shortcut) => {
        const wanted = cells.find((entry) => isShortcutOf(shortcut, entry.app, entry.launch));
        return wanted === undefined ? shortcut : { ...shortcut, cell: wanted.cell };
      }),
    );
  }

  /** Take one of the viewer's own shortcuts off at once, putting it back if the shell refuses. A refusal puts it
   *  back only while the shell has said nothing of the shortcuts since: a broadcast in the meantime is the shell's
   *  word on whether it is still there, and stands. */
  async removeShortcut(app: string, launch: string): Promise<void> {
    if (this.refuseWhileViewing("remove a shortcut")) return;
    const desktop = activeDesktop(this.state);
    if (desktop === null) return;
    const removed = findShortcut(this.state, desktop, app, launch);
    if (removed === undefined) return;
    const holder = shortcutHolderOf(desktop);
    this.takePersonShortcuts(
      holder,
      shortcutsOfDesktop(this.state, desktop).filter((candidate) => candidate !== removed),
    );
    const revision = this.shortcutsRevision;
    try {
      const answer = await this.deps.api.removeOwnShortcut(app, launch);
      this.takePersonShortcuts(answer.person, answer.shortcuts);
    } catch (error) {
      const now = shortcutsOfPerson(this.state.shortcutsByPerson, holder);
      const isPutBack =
        this.shortcutsRevision === revision && !now.some((candidate) => isShortcutOf(candidate, app, launch));
      if (isPutBack) this.takePersonShortcuts(holder, [...now, removed]);
      const whatFailed = isPutBack ? "Couldn't remove this shortcut, so it's back" : "Couldn't remove this shortcut";
      this.toastFailure(whatFailed, error, { isLasting: false, retry: () => void this.removeShortcut(app, launch) });
    }
  }

  /** Run a shortcut in its mode: focus raises the app's most recent window and runs the launch path only when there
   *  is none, but always runs a one-window app's POST launch path into that window (``resolveLaunchRun``). Before
   *  the apps are known (the inventory has not answered) the user is told to wait rather than that the app is
   *  missing. */
  async runLaunch(app: string, launch: string, mode: ShortcutMode): Promise<void> {
    const run = resolveLaunchRun(this.state, app, launch, mode);
    switch (run.kind) {
      case "raise":
        this.restoreWindow(run.windowId);
        return;
      case "open":
        // A focus shortcut whose window this client has never placed still has one on the desktop when another
        // client opened it: the shell finds it at the launch path and raises it here rather than opening a second.
        await this.launchAt(
          run.app,
          run.launch,
          {},
          { kind: mode === "focus" ? "focus" : "new" },
          { shortcut: { kind: "launch", app: run.app, launch: run.launch } },
        );
        return;
      case "connecting":
        this.toast(STILL_CONNECTING_NOTICE);
        return;
      case "unavailable":
        this.toastNotice(this.unavailableNotice(app, launch, run.reason), { isLasting: false });
        return;
    }
  }

  /** Why a shortcut of ``(app, launch)`` cannot run, named as the shortcut was made where its app is gone, with
   *  "Remove shortcut" when the active desktop shows one that will never run again, and an agent: the person cannot
   *  open what they meant to. */
  private unavailableNotice(app: string, launch: string, reason: UnavailableReason): FailureNotice {
    const desktop = activeDesktop(this.state);
    const shortcut = desktop === null ? undefined : findShortcut(this.state, desktop, app, launch);
    const removal = this.shortcutRemoval({ kind: "launch", app, launch });
    switch (reason.kind) {
      case "app_gone": {
        const name = shortcut?.app_display_name ?? "This shortcut's app";
        const message = appNotFoundSentence(name, NOTHING_OPENED);
        return this.noticeOf({ message, details: null, isHelpOwed: false }, removal, {
          agent: "shell",
          isStuck: true,
        });
      }
      case "launch_gone": {
        const label = shortcut?.launch_label ?? null;
        const message =
          label === null
            ? `${reason.displayName} can no longer open this shortcut.`
            : `${reason.displayName} no longer offers “${label}”, so ${NOTHING_OPENED}.`;
        const known = appByName(this.state, app);
        const agent: AgentAsk = known === undefined ? "shell" : { about: known, windowId: null };
        return this.noticeOf({ message, details: null, isHelpOwed: false }, removal, { agent, isStuck: true });
      }
      case "no_desktop":
        return this.plainNotice("Choose a desktop in the tray, then try again.");
    }
  }

  runShortcut(shortcut: DesktopShortcut): Promise<void> {
    if (this.refuseWhileViewing("run a shortcut")) return Promise.resolve();
    return this.runLaunch(shortcut.target.app, shortcut.target.launch, shortcut.mode);
  }

  /** The label of the app's launch path as this window last knew it, for a refusal that names it. */
  private launchLabelOf(appName: string, launchId: string): string | undefined {
    const app = appByName(this.state, appName);
    return (app === undefined ? null : launchPathOf(app, launchId))?.label;
  }

  /** The app and launch path a launcher row names, or null (told to ``report``) when the app no longer declares that
   *  path: it changed while the menu was open. */
  private launchOf(
    appName: string,
    launchId: string,
    report: FailureReport,
  ): { app: AppRecord; launchPath: LaunchPath } | null {
    const app = appByName(this.state, appName);
    const launchPath = app === undefined ? null : launchPathOf(app, launchId);
    if (app === undefined || launchPath === null) {
      report(
        this.plainNotice(`${this.displayNameOf(appName)} changed while this menu was open, so nothing was opened.`),
      );
      return null;
    }
    return { app, launchPath };
  }

  /** Run a launch-path row (launcher plan section 3.3): a GET launch path at its app's pin path raises the pinned
   *  window on the active desktop and opens nothing; a row of a one-window app launches into the window the
   *  desktop already holds (whichever client opened it; the shell raises it here) and opens one only when there
   *  is none; every other launches into a new window. A failure is toasted; answers whether the row ran. */
  async runLaunchRow(appName: string, launchId: string): Promise<boolean> {
    const found = this.launchOf(appName, launchId, (notice) => this.toastNotice(notice, { isLasting: false }));
    if (found === null) return false;
    const kind = launchRowKindOf(found.app, found.launchPath);
    if (kind === "focus") {
      const pinned = pinnedWindowOf(this.state, found.app.name);
      if (pinned !== null) {
        this.restoreWindow(pinned.id);
        return true;
      }
    }
    const target: LaunchTarget = { kind: kind === "one" ? "focus" : "new" };
    return (await this.launchAt(found.app.name, found.launchPath.id, {}, target)) !== null;
  }

  /** Run a free-text row with ``text`` (launcher plan section 3.2, post-launch-paths plan section 4.1),
   *  pinned-first: when the app has a pinned window on the active desktop, the launch runs into this client's view
   *  of it (the page the launch answers is pure, so a linked window is safe too) and the window is restored and
   *  raised; otherwise the launch opens a new window. False when the text cannot go (a GET launch path over the
   *  path bound) or the shell refused, each told to ``report`` when given (a page's start, which answers the page
   *  with it), else in a toast. A send the shell refused leaves the pinned window where it was. */
  runFreeText(
    appName: string,
    launchId: string,
    text: string,
    report?: FailureReport,
    whatFailed?: string,
    isAsk = false,
  ): Promise<boolean> {
    return this.runFreeTextRow(appName, launchId, text, { report, whatFailed, isAsk }, false);
  }

  /** ``runFreeText`` for the launcher's field, whose text stays in the field until this answers true: once the
   *  app took it, though its window could not be opened (which is toasted). A launch that fails before any app
   *  took it is asked again for up to ``LAUNCHER_SEND_BUDGET_MS``, and the user is told only of the failure it ends
   *  on. One text is on its way at a time: false, with nothing sent, while another is. */
  async sendLauncherText(appName: string, launchId: string, text: string): Promise<boolean> {
    if (this.isLauncherSendingNow) return false;
    this.isLauncherSendingNow = true;
    this.notifyListeners();
    let isTaken = false;
    try {
      const copy = {
        isTextKept: true,
        onTaken: () => {
          isTaken = true;
        },
      };
      return (await this.runFreeTextRow(appName, launchId, text, copy, true)) || isTaken;
    } finally {
      this.isLauncherSendingNow = false;
      this.notifyListeners();
    }
  }

  /** ``runFreeText`` for the phone's start sheet, which keeps its text until this answers true: once the app took
   *  it, though its window could not be opened (which is toasted). */
  async sendStartSheetText(appName: string, launchId: string, text: string): Promise<boolean> {
    let isTaken = false;
    const copy = {
      onTaken: () => {
        isTaken = true;
      },
    };
    return (await this.runFreeTextRow(appName, launchId, text, copy, false)) || isTaken;
  }

  private runFreeTextRow(
    appName: string,
    launchId: string,
    text: string,
    copy: LaunchFailureCopy,
    isAskedUntilTaken: boolean,
  ): Promise<boolean> {
    const toReport = copy.report ?? ((notice: FailureNotice) => this.toastNotice(notice, { isLasting: false }));
    const found = this.launchOf(appName, launchId, toReport);
    if (found === null) return Promise.resolve(false);
    const disabledReason = textRowDisabledReason(found.launchPath, text);
    if (disabledReason !== null) {
      toReport(this.plainNotice(disabledReason));
      return Promise.resolve(false);
    }
    const params = freeTextParams(found.launchPath, text);
    return this.launchPinnedFirst(found.app.name, found.launchPath.id, params, copy, isAskedUntilTaken);
  }

  /** Run a launch path with ``params`` into the app's pinned window on the active desktop when there is one (the
   *  window restored and raised), else into a new window; a failure goes to ``copy.report`` when given, else to a
   *  toast. Asked again while no app has taken it when ``isAskedUntilTaken``
   *  (``launchAtUntilTaken``). Whether the shell accepted the launch. */
  private async launchPinnedFirst(
    appName: string,
    launchId: string,
    params: Record<string, string>,
    copy: LaunchFailureCopy = {},
    isAskedUntilTaken = false,
  ): Promise<boolean> {
    const pinned = pinnedWindowOf(this.state, appName);
    const target: LaunchTarget = pinned === null ? { kind: "new" } : { kind: "window", windowId: pinned.id };
    let launchCopy = copy;
    if (pinned !== null) {
      const name = this.displayNameOf(appName);
      launchCopy = {
        ...copy,
        whatFailed:
          copy.whatFailed ??
          (copy.isTextKept === true
            ? `Couldn't send that to ${name}, so your text is still in the box`
            : `Couldn't send that to ${name}`),
        retry: () => void this.launchPinnedFirst(appName, launchId, params, copy, isAskedUntilTaken),
      };
    }
    const launched = isAskedUntilTaken
      ? await this.launchAtUntilTaken(appName, launchId, params, target, launchCopy)
      : await this.launchAt(appName, launchId, params, target, launchCopy);
    if (launched === null) return false;
    if (pinned !== null) this.restoreWindow(pinned.id);
    return true;
  }

  /** A page's ``shell:draft-text`` (element-reference-menu plan section 6): the text is drafted into the pinned
   *  window that takes a draft, else through the first draft row of the machine; with neither the user is told. A
   *  draft that could not be made is toasted or, given ``report``, handed to it. */
  async draftText(text: string, report?: FailureReport): Promise<boolean> {
    if (draftTargetOf(this.state) !== null) return this.draftIntoPinnedWindow(text, true, "page-draft", report);
    const [draftRow] = draftRowsOf(openableApps(this.state));
    if (draftRow === undefined) {
      if (report === undefined) this.toast(NO_DRAFT_APP_REASON);
      else report(this.plainNotice(`${NO_DRAFT_APP_REASON}.`));
      return false;
    }
    return this.runFreeText(draftRow.app.name, draftRow.launchPath.id, text, report);
  }

  /** A page's ``shell:start-with-text`` (launcher plan section 3.7), and where an ask goes that has no chat about
   *  an app to take it: the primary text action runs with the text (the main chat on a stock machine). Settles once
   *  the window is on the desktop, or with the failure for the caller to tell: nothing is
   *  toasted. */
  startWithText(text: string): Promise<StartOutcome> {
    return this.startTextAction(text, false);
  }

  /** ``startWithText``, for the person's own text or (``isAsk``) for an ask the shell wrote. */
  private async startTextAction(text: string, isAsk: boolean): Promise<StartOutcome> {
    const refusal = this.startRefusalWhileViewing();
    if (refusal !== null) return refusal;
    const [row] = freeTextRowsOf(openableApps(this.state));
    if (row === undefined) {
      return { isOpened: false, failure: { message: `${NO_TEXT_APP_REASON}.`, details: null, isHelpOwed: false } };
    }
    return this.startOutcomeOf(
      row.app,
      (report, whatFailed) => this.runFreeText(row.app.name, row.launchPath.id, text, report, whatFailed, isAsk),
      isAsk,
    );
  }

  /** A page's ``shell:ask-agent`` ("Ask an agent to fix this"; ``windowId`` is the asking page's window, null for
   *  an ask of the shell's own): an ask about that window's app, pressed in that window, sent as ``askAgentAbout``
   *  sends one. Settles as ``startWithText`` does. */
  askAgent(text: string, windowId: string | null, delivery: AskDelivery = "app-chat"): Promise<StartOutcome> {
    const asking = windowId === null ? null : findWindow(this.state, windowId);
    const about = asking === null ? undefined : appByName(this.state, asking.window.app);
    return this.askAgentAbout(text, about ?? null, asking?.window.id ?? null, delivery);
  }

  /** The one place an ask becomes the message an agent reads: the assist command and the app and window it came
   *  from (``about``, and ``besideWindowId`` when it was pressed in a window) go in front of ``text``
   *  (``assistRequest``). It is sent to the chat about ``about``, through the first launch path of the machine about
   *  an app that takes text (``appAskLaunchOf``), whose page is put on screen by the show rule and laid out beside the
   *  window, as "Chat about this app" lays it out. With no app, an internal one, no such launch path, or the
   *  ``main-chat`` delivery, the primary text action runs with it instead; the ``draft`` delivery leaves it unsent in
   *  a chat's message box. */
  private async askAgentAbout(
    text: string,
    about: AppRecord | null,
    besideWindowId: string | null,
    delivery: AskDelivery = "app-chat",
  ): Promise<StartOutcome> {
    const refusal = this.startRefusalWhileViewing();
    if (refusal !== null) return refusal;
    const origin: AskOrigin | null =
      about === null ? null : { appName: about.name, appDisplayName: about.display_name, windowId: besideWindowId };
    const message = assistRequest(text, origin);
    if (delivery === "draft") {
      // The draft's own failure is the answer, told by the caller: nothing is toasted here.
      const reported: FailureNotice[] = [];
      const isDrafted = await this.draftText(message, (notice) => reported.push(notice));
      if (isDrafted) return { isOpened: true };
      const [told] = reported;
      return {
        isOpened: false,
        failure:
          told === undefined
            ? { message: `${ASK_NOT_DRAFTED_REASON}.`, details: null, isHelpOwed: false }
            : { message: told.message, details: told.details, isHelpOwed: told.isHelpOwed },
      };
    }
    const launch = delivery === "main-chat" ? null : this.askLaunchAbout(about);
    if (about === null || launch === null) return this.startTextAction(message, true);
    const params = appAskParams(launch.launchPath, about, message);
    return this.startOutcomeOf(
      launch.app,
      async (report, whatFailed) => {
        const target: LaunchTarget = besideWindowId === null ? { kind: "show" } : { kind: "show", besideWindowId };
        const copy = { whatFailed, report, isAsk: true };
        const shown = await this.launchAt(launch.app.name, launch.launchPath.id, params, target, copy);
        return shown !== null;
      },
      true,
    );
  }

  /** The launch an ask about ``about`` runs: the machine's first launch path about an app that takes text, for an app
   *  that is not internal; null where the ask runs the primary text action instead. */
  private askLaunchAbout(about: AppRecord | null): AppLaunch | null {
    return about === null || about.internal ? null : appAskLaunchOf(openableApps(this.state));
  }

  /** The refusal a start gets while this client views somebody else's desktop, for the caller to tell; null on a
   *  desktop of its own. Read before anything launches, since a refused launch toasts. */
  private startRefusalWhileViewing(): StartOutcome | null {
    if (this.viewedDesktop() === null) return null;
    console.info("[si] refused to start a chat while viewing somebody else's desktop");
    return {
      isOpened: false,
      failure: { message: `${STOP_VIEWING_FIRST_NOTICE}.`, details: null, isHelpOwed: false },
    };
  }

  /** How ``launch`` went, as a start answers it: opened, or the failure the launch reported, else the fallback
   *  that names ``app``, the app the launch ran. */
  private async startOutcomeOf(
    app: AppRecord,
    launch: (report: FailureReport, whatFailed: string) => Promise<boolean>,
    isAsk: boolean,
  ): Promise<StartOutcome> {
    const whatFailed = `${app.display_name} couldn't open that`;
    let failure: FailureNotice | null = null;
    const isOpened = await launch((notice) => {
      failure = notice;
    }, whatFailed);
    if (isOpened) return { isOpened: true };
    const told: FailureMessage = failure ?? {
      // An ask's failure offers no second ask, so its sentence says nothing of trying again.
      message: fallbackSentence(whatFailed, { retry: isAsk ? "none" : "redo" }),
      details: null,
      isHelpOwed: true,
    };
    return {
      isOpened: false,
      failure: { message: told.message, details: told.details, isHelpOwed: told.isHelpOwed },
    };
  }

  /** The desktop an open goes to: the active one, or on a phone the first, where a window opened out of sight
   *  is minimized at the bottom of every other client's stack and nobody's own desktop moves. */
  private openingDesktopId(): string | null {
    if (this.isPhoneLayout()) return this.state.desktops[0]?.id ?? null;
    return this.state.activeDesktopId;
  }

  /** Every open goes through the shell's one route; the answer is applied at once and the layout
   *  refetched for the stamp the shell wrote. A phone opens out of sight and shows the window itself. A window that
   *  waits on the desktop because this client has only pop-outs open gets a notice to reopen the main window.
   *  Answers the window id, or null when the shell refused. */
  async openWindowAt(app: string, path: string, ifPresent: IfPresent): Promise<string | null> {
    const desktopId = this.openingDesktopId();
    if (desktopId === null) return null;
    const isMinimized = this.isPhoneLayout();
    const known = appByName(this.state, app);
    // The shell writes the new placement over the stored layout, and the refetch takes that: a gesture
    // still waiting in the debounce goes into the file first or it is lost.
    await this.flushPendingSave();
    let outcome: WindowOpenOutcome;
    try {
      outcome = await this.deps.api.openWindow(desktopId, {
        app,
        path,
        clientId: this.deps.clientId,
        ifPresent,
        isMinimized,
      });
    } catch (error) {
      this.toastFailure(`${this.displayNameOf(app)} couldn't be opened`, error, {
        isLasting: false,
        app: known,
        isOpen: true,
        isAboutApp: true,
        retry: () => void this.openWindowAt(app, path, ifPresent),
      });
      return null;
    }
    this.takeOpened(desktopId, outcome.window, outcome.isNew, isMinimized);
    if (outcome.hasNoDesktopWindow) this.toast(SHOWN_WITH_NO_DESKTOP_WINDOW_NOTICE);
    return outcome.window.id;
  }

  /** A window the shell opened or answered for this client, applied at once; the phone shows it. */
  private takeOpened(desktopId: string, window: WindowRecord, isNew: boolean, isMinimized: boolean): void {
    this.dispatch({
      type: "window_opened_here",
      desktopId,
      window,
      isNew,
      isMinimized,
      backdrop: this.knownBackdrop(),
    });
    void this.refetchLayout();
    if (this.isPhoneLayout()) this.showOnPhone({ kind: "window", windowId: window.id });
  }

  /** Run a launch path through the shell's launch route (post-launch-paths plan section 5.3): the shell resolves the
   *  page (built for a GET launch path, asked of the app for a POST one) and opens a window there, points the
   *  named window at it, or shows it by the show rule. An opened, focused, or shown window is taken as an open
   *  is; a navigated one (the named window, or the pinned window a show pointed at the page) as this client's own
   *  navigation, so the page follows. Answers the window's id, or null when the shell refused (told to the user, in
   *  ``copy``'s words and where it says). */
  async launchAt(
    app: string,
    launchId: string,
    params: Readonly<Record<string, string>>,
    target: LaunchTarget,
    copy: LaunchFailureCopy = {},
  ): Promise<string | null> {
    const attempt = await this.attemptLaunch(app, launchId, params, target);
    if (attempt.kind !== "failed") return this.takeLaunched(attempt, copy);
    await this.tellLaunchFailure(app, launchId, params, target, attempt, copy);
    return null;
  }

  /** ``launchAt``, asked again while the launch fails before any app took it (``LaunchNotTakenError``), further
   *  apart each time, until ``LAUNCHER_SEND_BUDGET_MS`` after the first ask; the user is told only of the failure
   *  it ends on. */
  private async launchAtUntilTaken(
    app: string,
    launchId: string,
    params: Readonly<Record<string, string>>,
    target: LaunchTarget,
    copy: LaunchFailureCopy,
  ): Promise<string | null> {
    const deadline = Date.now() + LAUNCHER_SEND_BUDGET_MS;
    for (let asked = 0; ; asked += 1) {
      const attempt = await this.attemptLaunch(app, launchId, params, target);
      if (attempt.kind !== "failed") return this.takeLaunched(attempt, copy);
      const remaining = deadline - Date.now();
      if (!(attempt.error instanceof LaunchNotTakenError) || remaining <= 0) {
        await this.tellLaunchFailure(app, launchId, params, target, attempt, copy);
        return null;
      }
      const wait = Math.min(LAUNCHER_SEND_FIRST_WAIT_MS * 2 ** asked, LAUNCHER_SEND_LONGEST_WAIT_MS, remaining);
      await new Promise((resolve) => setTimeout(resolve, wait));
    }
  }

  /** The window a launch that was not refused came to: a launch the app took whose window the shell could not
   *  record is told, though it went through. */
  private takeLaunched(attempt: Exclude<LaunchAttempt, { kind: "failed" }>, copy: LaunchFailureCopy): string | null {
    if (attempt.kind === "stood-down") return null;
    if (attempt.unsavedKind !== null) {
      const name = attempt.asked.app?.display_name ?? "This app";
      const lead = tookLaunchLead(name, attempt.asked.launchPath, copy.isAsk === true);
      this.toastNotice(this.unsavedLaunchNotice(lead, attempt.unsavedKind), { isLasting: false });
    }
    return attempt.windowId;
  }

  /** Tell a launch's failure in ``copy``'s words and where it says. */
  private async tellLaunchFailure(
    app: string,
    launchId: string,
    params: Readonly<Record<string, string>>,
    target: LaunchTarget,
    attempt: Extract<LaunchAttempt, { kind: "failed" }>,
    copy: LaunchFailureCopy,
  ): Promise<void> {
    const { app: known, launchPath } = attempt.asked;
    const asked: AskedFor = {
      app: known,
      launchLabel: launchPath?.label,
      isOpen: true,
      isAboutApp: true,
      isTextKept: copy.isTextKept === true && launchPath !== null && launchPath.text_param !== null,
      shortcut: copy.shortcut,
      retriedBy: copy.isAsk === true ? "nothing" : undefined,
      retry:
        copy.report !== undefined || copy.isTextKept === true
          ? undefined
          : (copy.retry ?? (() => void this.launchAt(app, launchId, params, target, copy))),
    };
    // Lasting for every launch, a shortcut's included: a page's draft has already let go of the text it carried,
    // which only the toast's Try again still holds, and an app's own reason waits behind "See details".
    const shown = copy.report ?? ((notice: FailureNotice) => this.toastNotice(notice, { isLasting: true }));
    // A user's own app's faults are not Imbue's bugs, so a failure of its launch offers no bug report.
    const tell = (notice: FailureNotice): void =>
      shown(this.isBuiltInApp(app) ? notice : { ...notice, isBugReportOffered: false });
    const kind = refusalKindOf(describeRequestFailure(attempt.error));
    if (kind === "launched_not_opened" || kind === "launched_not_opened_out_of_space") copy.onTaken?.();
    const whatFailed = copy.whatFailed ?? `${this.displayNameOf(app)} couldn't open that`;
    await this.tellFailure(whatFailed, attempt.error, asked, tell);
  }

  /** One ask of the shell's launch route, with nothing told: what it came to, and the app and launch path as this
   *  window knew them when it asked. */
  private async attemptLaunch(
    app: string,
    launchId: string,
    params: Readonly<Record<string, string>>,
    target: LaunchTarget,
  ): Promise<LaunchAttempt> {
    if (this.refuseWhileViewing(`open ${app}`)) return { kind: "stood-down" };
    // A launch into a named window runs on that window's desktop, a show beside one on that window's; any other on
    // the desktop an open goes to.
    const named =
      target.kind === "window"
        ? findWindow(this.state, target.windowId)
        : target.kind === "show" && target.besideWindowId !== undefined
          ? findWindow(this.state, target.besideWindowId)
          : null;
    const desktopId = named?.desktop.id ?? this.openingDesktopId();
    if (desktopId === null) return { kind: "stood-down" };
    const isMinimized = this.isPhoneLayout();
    const known = appByName(this.state, app);
    const asked: LaunchAsked = { app: known, launchPath: known === undefined ? null : launchPathOf(known, launchId) };
    await this.flushPendingSave();
    let outcome: LaunchOutcome;
    try {
      outcome = await this.deps.api.launch(desktopId, {
        app,
        launch: launchId,
        params,
        clientId: this.deps.clientId,
        target,
        isMinimized,
      });
    } catch (error) {
      return { kind: "failed", error, asked };
    }
    const launched: LaunchAttempt = {
      kind: "launched",
      windowId: outcome.window.id,
      unsavedKind: outcome.unsavedKind,
      asked,
    };
    if (target.kind === "window") {
      if (named !== null) this.applyOwnNavigation(named, outcome.window);
      return launched;
    }
    if (target.kind === "show") {
      const shown = findWindow(this.state, outcome.window.id);
      if (shown !== null && shown.window.path !== outcome.window.path) this.applyOwnNavigation(shown, outcome.window);
    }
    this.takeOpened(desktopId, outcome.window, outcome.isNew, isMinimized);
    return launched;
  }

  /** What a launch the app took says when the shell could not record where its window is (``lead`` names the
   *  launch: "Your message was sent to Chat"): the window shows what was asked for, but may be back where it was
   *  after a reload. */
  private unsavedLaunchNotice(lead: string, unsavedKind: "out_of_space" | "not_saved"): FailureNotice {
    if (unsavedKind === "out_of_space") {
      const told = {
        message: `${lead}, but this workspace is out of space, so window changes can't be saved.`,
        details: null,
        isHelpOwed: true,
      };
      return this.noticeOf(told, [], { agent: "shell", task: freeSpaceTask(told) });
    }
    return this.noticeOf(
      {
        message: `${lead}, but its window's position couldn't be saved, so it may move back after a reload.`,
        details: null,
        isHelpOwed: true,
      },
      [],
      { agent: "shell" },
    );
  }

  /** ``shell:open {path, ifPresent}`` from a page: a window of the posting window's own app, on its desktop. */
  async openPathFromWindow(windowId: string, path: string, ifPresent: IfPresent): Promise<void> {
    const found = findWindow(this.state, windowId);
    if (found === null) return;
    if (!this.isPhoneLayout() && found.desktop.id !== this.state.activeDesktopId) {
      await this.switchDesktop(found.desktop.id);
    }
    if (ifPresent === "focus") await this.focusOrOpenWindowAt(found.window.app, path);
    else await this.openWindowAt(found.window.app, path, ifPresent);
  }

  async closeWindow(windowId: string): Promise<void> {
    if (this.refuseWhileViewing("close a window")) return;
    const found = findWindow(this.state, windowId);
    if (found === null) return;
    // The shell drops the window from this client's stored layout and stamps the rewrite, and the refetch
    // its broadcast triggers takes that: a gesture still waiting in the debounce goes into the file first
    // or it is lost.
    await this.flushPendingSave();
    try {
      await this.deps.api.closeWindow(found.desktop.id, windowId, this.deps.clientId);
    } catch (error) {
      this.toastFailure("This window couldn't be closed", error, {
        isLasting: false,
        retry: () => void this.closeWindow(windowId),
      });
      return;
    }
    this.dispatch({ type: "window_closed_here", desktopId: found.desktop.id, windowId });
  }

  /** The Imbue Studio close chord: the focused window is told, then closed for everyone; a pinned window, which is never
   *  closed, is minimized instead. */
  async closeFocusedWindow(): Promise<void> {
    // In a solo shell the chord belongs to the chrome, which closes the desktop window instead; the focused
    // window here would be some other window of the desktop.
    if (this.soloWindowId !== null) return;
    // A phone's focused window is the one it shows.
    const focused = this.isPhoneLayout() ? (shownWindowOf(this.state)?.id ?? null) : activeFocusedWindowId(this.state);
    if (focused === null) return;
    if (findWindow(this.state, focused)?.window.is_pinned === true) {
      this.closePinnedWindowHere(focused);
      return;
    }
    this.pageDriver?.requestClose(focused);
    // A page that owns the chord (a browser closing one of its tabs) keeps its window.
    if (this.pageDriver?.ownsCloseChord(focused) === true) return;
    await this.closeWindow(focused);
  }

  /** What every human-facing Close does (the title bar's control, the two menus): close the window for everyone,
   *  or, for a pinned window, which is never closed for everyone, close it for this client alone (minimized, and
   *  its entry out of this client's bar until something shows it again), so the habit of reaching for the control
   *  holds. */
  async closeOrMinimizeWindow(windowId: string): Promise<void> {
    if (this.refuseWhileViewing("close a window")) return;
    if (findWindow(this.state, windowId)?.window.is_pinned === true) {
      this.closePinnedWindowHere(windowId);
      return;
    }
    await this.closeWindow(windowId);
  }

  /** Close a pinned window for this client: minimized, and its entry out of this client's bar (the shared window
   *  is never closed; showing it again lists the entry back). The raw minimize, not ``minimizeWindow``, whose
   *  relisting of a plain minimize would undo the very flag this writes. */
  private closePinnedWindowHere(windowId: string): void {
    this.dispatch({ type: "window_minimized", windowId });
    this.setPinnedEntryShown(windowId, false);
  }

  /** Raise a window to the top of the stack, unless a move or resize of another window is in progress: the
   *  gestured window holds the top until its gesture ends, and a raise that arrives meanwhile (a page reporting
   *  focus as the chrome window's focus comes back mid-drag) is not the user choosing that window. Dropped
   *  rather than deferred, since the gesture's end raises its own window again. */
  raiseWindow(windowId: string): void {
    if (this.refuseWhileViewing("raise a window")) return;
    if (this.isAnotherWindowGestured(windowId)) return;
    // Raising shows the window, so a pinned entry a close took out of the bar is listed back.
    if (!this.isPinnedEntryShown(windowId)) this.setPinnedEntryShown(windowId, true);
    this.dispatch({ type: "window_raised", windowId });
  }

  private isAnotherWindowGestured(windowId: string): boolean {
    const gesture = this.gesture;
    if (gesture === null) return false;
    return (gesture.kind === "move" || gesture.kind === "resize") && gesture.windowId !== windowId;
  }

  minimizeWindow(windowId: string): void {
    if (this.refuseWhileViewing("minimize a window")) return;
    // Minimizing is not closing: a pinned window whose entry a close took out of the bar, revealed again since
    // (a launch, the shell's show op), is relisted here, so the minimize dims its entry instead of vanishing it.
    if (!this.isPinnedEntryShown(windowId)) this.setPinnedEntryShown(windowId, true);
    this.dispatch({ type: "window_minimized", windowId });
  }

  /** Restore a minimized window (the taskbar's verb): raised; on a phone, shown. */
  restoreWindow(windowId: string): void {
    if (this.refuseWhileViewing("restore a window")) return;
    if (this.isPhoneLayout()) {
      this.showOnPhone({ kind: "window", windowId });
      return;
    }
    this.raiseWindow(windowId);
  }

  setWindowState(windowId: string, state: WindowState): void {
    if (this.refuseWhileViewing("resize a window")) return;
    this.dispatch({ type: "window_state_set", windowId, state });
  }

  /** Place a window at a fraction of the backdrop -- the size menu's halves and quarters, which no
   *  window state stands for. Normal, shown and raised, as a drag that ends away from an edge leaves it. The height
   *  it gives a window whose app fits it to its page is the person's own, as a resize's is. */
  setWindowFrame(windowId: string, frame: Frame): void {
    this.dispatch({ type: "window_frame_set", windowId, frame });
    this.keepHeightSetByHand(windowId);
  }

  /** Maximize a window, or bring a maximized one back to its kept frame. A window whose app declares it cannot
   *  maximize never is, so for one this only brings it back, from whatever state its stored placement holds. */
  toggleMaximized(windowId: string): void {
    const placement = placementOf(this.state.layout, windowId);
    if (placement.state === "MAXIMIZED" || !windowSettingsOf(this.state, windowId).can_maximize) {
      this.dispatch({ type: "window_restored", windowId });
    } else {
      this.dispatch({ type: "window_state_set", windowId, state: "MAXIMIZED" });
    }
  }

  /** Fill the viewport with a window (the title bar's and the menu's "Fullscreen"), or bring a fullscreen window
   *  back to its kept frame (the strip's "Exit fullscreen"). Immersive mode is the chrome's own layer and is left
   *  as it is (the Screen spec, D13). */
  toggleFullscreen(windowId: string): void {
    if (this.refuseWhileViewing("resize a window")) return;
    const placement = placementOf(this.state.layout, windowId);
    if (placement.state === "FULLSCREEN") this.dispatch({ type: "window_restored", windowId });
    else this.dispatch({ type: "window_state_set", windowId, state: "FULLSCREEN" });
  }

  /** Pull a window out into a desktop window of the embedder's own without a drag (the window menu's "Open in
   *  its own window"): the chrome opens it beside its window, at the size the window renders here. The
   *  placement is saved first, since the chrome's new window reads it as soon as it loads. */
  async detachWindow(windowId: string): Promise<void> {
    if (!this.canPopOut || !this.isPopOutVerbOwn(windowId) || findWindow(this.state, windowId) === null) return;
    this.dispatch({ type: "window_detached", windowId });
    await this.flushPendingSave();
    this.showDetachedWindow(windowId);
  }

  /** Raise (or reopen) the desktop window a pulled-out window is shown in, at the size the window renders here. */
  showDetachedWindow(windowId: string): void {
    if (findWindow(this.state, windowId) === null) return;
    const rect = this.renderedRect(placementOf(this.state.layout, windowId));
    this.popOut.requestPopOut(this.popOutRequestFor(windowId, rect));
  }

  /** What the chrome is asked for when a window is pulled out: the window's title and the size its desktop
   *  window is to have. */
  private popOutRequestFor(windowId: string, size: PixelSize): PopOutRequest {
    const found = findWindow(this.state, windowId);
    const title =
      found === null ? "" : effectiveWindowTitle(this.state, found.window, appByName(this.state, found.window.app));
    return { windowId, title, width: size.width, height: size.height };
  }

  /** Tell the chrome about a title-bar drag it is to watch: the window as it renders at ``rect``, held at
   *  ``pointer``. Sent again when the dragged window changes size (a snapped window un-snapping). */
  private announceWindowDrag(windowId: string, rect: PixelRect, pointer: PixelPoint): void {
    const grab = {
      x: Math.min(Math.max(pointer.x - rect.x, 0), rect.width),
      y: Math.min(Math.max(pointer.y - rect.y, 0), rect.height),
    };
    this.popOut.beginWindowDrag({ ...this.popOutRequestFor(windowId, rect), grabX: grab.x, grabY: grab.y });
  }

  /** Bring a pulled-out window back to the desktop (``minds:reattach-window``, the entry's menu): shown and
   *  raised, at ``frame`` when a drop back onto the desktop named one. The window's own desktop is shown first
   *  when the client has moved to another meanwhile (the chrome names a window, not a desktop). Saved at once,
   *  and in a solo shell reported only once saved: the chrome closes that shell's desktop window on the report,
   *  which would abort a save still on its way. */
  async reattachWindow(windowId: string, frame: Frame | null): Promise<void> {
    if (!this.isPopOutVerbOwn(windowId)) return;
    const found = findWindow(this.state, windowId);
    if (found === null) return;
    if (found.desktop.id !== this.state.activeDesktopId) await this.switchDesktop(found.desktop.id);
    this.isReportHeldForSave = this.soloWindowId !== null;
    this.dispatch({ type: "window_reattached", windowId, frame });
    await this.flushPendingSave();
    this.isReportHeldForSave = false;
    this.reportDetachedWindows();
  }

  /** Whether a pull-out verb for ``windowId`` is this shell's to apply: any window's in a desktop shell, and only
   *  its own window's in a solo shell, whose desktop and arrangement belong to the client's main window. Checked
   *  before the verb's side effects (a desktop switch, an ask of the chrome), which ``dispatch`` cannot refuse. */
  private isPopOutVerbOwn(windowId: string): boolean {
    return this.soloWindowId === null || windowId === this.soloWindowId;
  }

  /** A taskbar entry's click: minimize the focused window, else show it as ``showWindow`` does. */
  toggleTaskbarEntry(windowId: string): void {
    if (activeFocusedWindowId(this.state) === windowId) this.minimizeWindow(windowId);
    else this.showWindow(windowId);
  }

  /** Put a window on screen without ever putting it away: for a pulled-out window, its own desktop window; otherwise
   *  restore and raise when minimized, raise otherwise. */
  showWindow(windowId: string): void {
    const placement = placementOf(this.state.layout, windowId);
    if (placement.is_detached) {
      this.showDetachedWindow(windowId);
      return;
    }
    if (placement.is_minimized) this.restoreWindow(windowId);
    else this.raiseWindow(windowId);
  }

  refreshWindow(windowId: string): void {
    this.pageDriver?.reload(windowId);
  }

  /** A page reported where it is; posted to the window's location route when it differs from the stored
   *  record (this client's own for an independent window), and the record the route answers is taken at once,
   *  so the stored path is the reported one before the broadcast lands (a broadcast from another cause
   *  meanwhile must not read the report as a move to follow). Answers whether the shell took the report (or had
   *  nothing to take); false when it refused. */
  async reportLocation(windowId: string, path: string, title: string): Promise<boolean> {
    // A viewed window's location is its owner's to write: the report is refused quietly (a page reports on every
    // load, which is nobody's gesture), and the page follows the stored path again.
    if (this.viewedDesktop() !== null) return false;
    const found = findWindow(this.state, windowId);
    if (found === null) return false;
    const seen = effectiveWindow(this.state, found.window);
    if (seen.path === path && seen.title === title) return true;
    this.latestReportedPaths.set(windowId, path);
    let reported: WindowRecord;
    try {
      reported = await this.deps.api.reportWindowLocation(found.desktop.id, windowId, this.deps.clientId, path, title);
    } catch (error) {
      console.warn(`[si] the shell did not take the location of ${windowId}`, error);
      return false;
    }
    if (this.latestReportedPaths.get(windowId) !== path) return true;
    this.latestReportedPaths.delete(windowId);
    this.dispatch({ type: "window_location_reported", desktopId: found.desktop.id, window: reported });
    return true;
  }

  async quitApp(appName: string): Promise<void> {
    try {
      await this.deps.api.quitApp(appName);
    } catch (error) {
      // Lasting: Quit closed the app's windows before the stop failed, so no window is left to Quit from again.
      this.toastFailure(`${this.displayNameOf(appName)} couldn't be quit`, error, {
        isLasting: true,
        app: appByName(this.state, appName),
        isAboutApp: true,
        retry: () => void this.quitApp(appName),
      });
    }
  }

  /** Open the launcher's menu; not while a text sent from its field is on its way, when no row can run. */
  openLauncher(): void {
    if (this.isLauncherOpenNow || this.isLauncherSendingNow) return;
    this.isLauncherOpenNow = true;
    this.notifyListeners();
  }

  closeLauncher(): void {
    if (!this.isLauncherOpenNow) return;
    this.isLauncherOpenNow = false;
    this.notifyListeners();
  }

  /** A drag of a window's title bar began (past the threshold) at ``pointer``, in backdrop pixels. */
  beginWindowMove(windowId: string, pointer: PixelPoint): void {
    const placement = placementOf(this.state.layout, windowId);
    const startRect = this.renderedRect(placement);
    // A solo shell shows one window edge to edge; there is no desktop to pull a window out of.
    const isWatched = this.canPopOut && this.soloWindowId === null;
    this.releasedWatchedDrag = null;
    this.gesture = {
      kind: "move",
      windowId,
      startRect,
      startPointer: pointer,
      currentRect: startRect,
      zone: null,
      isUnsnapped: false,
      isWatched,
      isTearingOut: false,
    };
    this.raiseWindow(windowId);
    if (isWatched) this.announceWindowDrag(windowId, startRect, pointer);
    this.notifyListeners();
  }

  /** The pointer moved during a window drag. The gesture's rectangle and zone are updated with no
   *  redraw (a redraw per pointer event re-renders the whole desktop and repositions every live
   *  page): the App paints them straight onto the window, its page, and the snap preview, and
   *  ``gestureRectFor`` and ``snapPreviewRect`` keep answering the live values, so a redraw from
   *  any other cause mid-drag renders the same thing. */
  updateWindowMove(pointer: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "move") return;
    const placement = placementOf(this.state.layout, gesture.windowId);
    let start = gesture;
    if (placement.state !== "NORMAL" && !gesture.isUnsnapped) {
      const distance = Math.hypot(pointer.x - gesture.startPointer.x, pointer.y - gesture.startPointer.y);
      if (distance < this.metrics.unsnapDistance) return;
      // Un-snap: the kept frame's size, as tall as it is drawn once normal, hung under the pointer at the grab
      // fraction, from here on a plain move.
      const grabFraction = (gesture.startPointer.x - gesture.startRect.x) / Math.max(gesture.startRect.width, 1);
      const grabOffsetY = (gesture.startPointer.y - gesture.startRect.y) / Math.max(this.backdrop.height, 1);
      const pointerFraction = {
        x: pointer.x / Math.max(this.backdrop.width, 1),
        y: pointer.y / Math.max(this.backdrop.height, 1),
      };
      const frame = unsnapFrame(this.keptFrameAsDrawn(placement), pointerFraction, grabFraction, grabOffsetY);
      const unsnappedRect = fitFrameToBackdrop(frame, this.backdrop, this.fitMetricsOf(start.windowId));
      start = { ...gesture, startRect: unsnappedRect, startPointer: pointer, isUnsnapped: true };
      // The window the chrome would pull out is a different size now, held elsewhere.
      if (start.isWatched) this.announceWindowDrag(start.windowId, unsnappedRect, pointer);
    }
    const delta = { x: pointer.x - start.startPointer.x, y: pointer.y - start.startPointer.y };
    const currentRect = movedRect(start.startRect, delta, this.backdrop, this.metrics);
    // While the chrome has the window out, no zone is offered; whether it is out is the chrome's word
    // (``setTearOut``), since the pointer events here stop at the chrome window's edge on some platforms. A window
    // that cannot maximize is never snapped either.
    const zone =
      start.isTearingOut || !windowSettingsOf(this.state, start.windowId).can_maximize
        ? null
        : snapZoneForRelease(pointer, this.backdrop, this.metrics.snapThreshold);
    this.gesture = { ...start, currentRect, zone };
  }

  endWindowMove(pointer: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "move") return;
    this.updateWindowMove(pointer);
    const settled = this.gesture;
    this.gesture = null;
    if (settled === null || settled.kind !== "move") return;
    const placement = placementOf(this.state.layout, settled.windowId);
    if (settled.isWatched) {
      this.popOut.endWindowDrag(settled.windowId, settled.isTearingOut, false);
      this.releasedWatchedDrag = {
        windowId: settled.windowId,
        isDetached: settled.isTearingOut,
        placementAtStart: placement,
      };
    }
    if (settled.isTearingOut) {
      // Released outside, and this shell saw the release itself (a pointer that does leave the chrome's window):
      // the window was detached and saved as it went out, so the gesture only ends.
    } else if (settled.zone !== null) {
      // The frame is untouched so restore returns to it (an un-snapped drag kept it too).
      this.dispatch({ type: "window_state_set", windowId: settled.windowId, state: settled.zone });
    } else if (placement.state === "NORMAL" || settled.isUnsnapped) {
      this.dispatch({
        type: "window_frame_set",
        windowId: settled.windowId,
        frame: frameFromPixels(settled.currentRect, this.backdrop),
      });
    }
    this.notifyListeners();
  }

  beginWindowResize(windowId: string, edge: ResizeEdge): void {
    const placement = placementOf(this.state.layout, windowId);
    // Resizing a snapped or maximized window first un-snaps it, at the rectangle it rendered at, whose height is
    // the person's own from here: the gesture ends where it draws the window, never at its page's height.
    const startRect = this.renderedRect(placement);
    this.gesture = { kind: "resize", windowId, edge, startRect, currentRect: startRect };
    if (placement.state !== "NORMAL") {
      this.dispatch({ type: "window_frame_set", windowId, frame: frameFromPixels(startRect, this.backdrop) });
      this.keepHeightSetByHand(windowId);
    } else {
      this.raiseWindow(windowId);
    }
    this.notifyListeners();
  }

  /** The pointer moved during a resize; no redraw, as for a move. */
  updateWindowResize(delta: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "resize") return;
    const currentRect = resizedRect(gesture.startRect, gesture.edge, delta, this.fitMetricsOf(gesture.windowId));
    this.gesture = { ...gesture, currentRect };
  }

  endWindowResize(delta: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "resize") return;
    this.updateWindowResize(delta);
    const settled = this.gesture;
    this.gesture = null;
    if (settled === null || settled.kind !== "resize") return;
    this.dispatch({
      type: "window_frame_set",
      windowId: settled.windowId,
      frame: frameFromPixels(settled.currentRect, this.backdrop),
    });
    if (settled.currentRect.height !== settled.startRect.height) this.keepHeightSetByHand(settled.windowId);
    this.notifyListeners();
  }

  /** A shortcut's icon was lifted out of the cell it is drawn in. */
  beginShortcutDrag(app: string, launch: string, pointer: PixelPoint): void {
    const key = shortcutKey(app, launch);
    const origin = this.placedShortcuts().find((entry) => placedShortcutKey(entry) === key);
    if (origin === undefined) return;
    this.gesture = {
      kind: "shortcut",
      app,
      launch,
      originCell: origin.cell,
      lift: { x: 0, y: 0 },
      targetCell: cellAtPoint(pointer, this.metrics, this.gridDimensions()),
    };
    this.notifyListeners();
  }

  /** The pointer moved during a shortcut drag. Only a new cell under it redraws: the room made is the same
   *  until then, and the lift itself is painted straight onto the icon (``paintShortcut``), a frame at a time. */
  updateShortcutDrag(pointer: PixelPoint, lift: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "shortcut") return;
    const targetCell = cellAtPoint(pointer, this.metrics, this.gridDimensions());
    const isSameTarget = isSameCell(targetCell, gesture.targetCell);
    this.gesture = { ...gesture, lift, targetCell };
    if (!isSameTarget) this.notifyListeners();
  }

  endShortcutDrag(pointer: PixelPoint, lift: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "shortcut") return;
    this.updateShortcutDrag(pointer, lift);
    const settled = this.gesture;
    this.gesture = null;
    // The arrangement goes in BEFORE the redraw: with the gesture gone and the shortcuts still recorded
    // in the cells they were in, a redraw here would put them both back for a frame.
    if (settled !== null && settled.kind === "shortcut") {
      void this.dropShortcut(settled.app, settled.launch, settled.targetCell, this.shortcutArrangement(settled));
    }
    this.notifyListeners();
  }

  /** Where the shortcuts sit right now: their placement over the current grid, with the room made for the
   *  one in the hand while a drag holds it over a cell. What the backdrop draws and what a drop commits. */
  placedShortcuts(): readonly PlacedShortcut[] {
    const gesture = this.gesture;
    if (gesture !== null && gesture.kind === "shortcut") return this.shortcutArrangement(gesture);
    return this.restingShortcuts();
  }

  /** Where the drawn shortcuts sit with nothing in the hand: their placement over the current grid. */
  private restingShortcuts(): readonly PlacedShortcut[] {
    const desktop = activeDesktop(this.state);
    if (desktop === null) return [];
    return placeShortcuts(drawnShortcutsOf(this.state, desktop), this.gridDimensions());
  }

  /** The box of the cell a shortcut is placed in, or null when the desktop shows no such shortcut: what the
   *  paint of a drop writes, as ``windowRect`` is for a window. For the one a drag holds this is the cell it
   *  would land in rather than the box it draws in, which its lift carries it out of. */
  shortcutRect(app: string, launch: string): PixelRect | null {
    const key = shortcutKey(app, launch);
    const entry = this.placedShortcuts().find((candidate) => placedShortcutKey(candidate) === key);
    return entry === undefined ? null : cellRect(entry.cell, this.metrics);
  }

  /** The arrangement ``gesture`` has made: the placement with the held shortcut in the cell under the pointer
   *  and the shortcut that was in it stepped aside. */
  private shortcutArrangement(gesture: ShortcutGesture): readonly PlacedShortcut[] {
    return withRoomMadeFor(
      this.restingShortcuts(),
      shortcutKey(gesture.app, gesture.launch),
      gesture.targetCell,
      this.gridDimensions(),
    );
  }

  /** A floating entry was lifted; ``grabOffset`` is where inside its box the pointer pressed. Nothing moves for
   *  an app with no pinned window on the active desktop. */
  beginFloatingEntryDrag(app: string, pointer: PixelPoint, grabOffset: PixelPoint): void {
    const current = this.presentationOf(app);
    if (current === null) return;
    const start = this.renderedFloatingEntryRect(app, current.position);
    this.gesture = { kind: "floating-entry", app, grabOffset, currentRect: start };
    this.updateFloatingEntryDrag(pointer);
  }

  /** The pointer moved during a floating entry drag; no redraw, as for a window move: the App paints the
   *  entry's rectangle straight onto it, and ``renderedFloatingEntryRect`` answers the live value meanwhile. */
  updateFloatingEntryDrag(pointer: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "floating-entry") return;
    const corner = { x: pointer.x - gesture.grabOffset.x, y: pointer.y - gesture.grabOffset.y };
    const clamped = floatingPositionFromPixels(corner, this.backdrop, this.metrics);
    this.gesture = { ...gesture, currentRect: floatingEntryRect(clamped, this.backdrop, this.metrics) };
  }

  /** The rectangle the desktop draws a floating entry at now, from the app alone: the drag's while one moves it,
   *  else its stored position's. What the paint of a drag writes onto the entry per pointer move and when the
   *  gesture ends, as ``windowRect`` is for a window. */
  floatingEntryRectOf(app: string): PixelRect {
    return this.renderedFloatingEntryRect(app, this.presentationOf(app)?.position ?? null);
  }

  /** The drag ended: the position is written to the client record, once. */
  endFloatingEntryDrag(pointer: PixelPoint): void {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "floating-entry") return;
    this.updateFloatingEntryDrag(pointer);
    const settled = this.gesture;
    this.gesture = null;
    this.notifyListeners();
    if (settled === null || settled.kind !== "floating-entry") return;
    const current = this.presentationOf(settled.app);
    if (current === null) return;
    const position = floatingPositionFromPixels(settled.currentRect, this.backdrop, this.metrics);
    void this.setEntryPresentation(settled.app, { ...current, position });
  }

  cancelGesture(): void {
    if (this.gesture === null) return;
    const cancelled = this.gesture;
    this.gesture = null;
    // A watched drag cancelled mid-way (Escape, the browser): the chrome drops any window it was dragging, and
    // one that was out comes back to the desktop.
    if (cancelled.kind === "move" && cancelled.isWatched) {
      this.popOut.endWindowDrag(cancelled.windowId, false, true);
      if (cancelled.isTearingOut) this.bringBackDraggedWindow(cancelled.windowId);
    }
    this.notifyListeners();
  }

  private scheduleSave(): void {
    if (this.saveTimer !== null) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => {
      this.saveTimer = null;
      void this.save();
    }, SAVE_DEBOUNCE_MS);
  }

  /** Save now if a gesture is waiting, and wait for any save already on its way. */
  async flushPendingSave(): Promise<void> {
    if (this.saveTimer !== null) {
      clearTimeout(this.saveTimer);
      this.saveTimer = null;
    }
    await this.save();
  }

  private save(): Promise<void> {
    if (this.saveInFlight !== null) return this.saveInFlight.then(() => this.save());
    // A viewed desktop's layout is the owner's, read-only: nothing a viewing window holds is this client's to
    // save (the multiplayer spec, section 8.3), and the next refresh resets anything that slipped through.
    if (this.viewedDesktop() !== null) return Promise.resolve();
    if (!isLayoutDirty(this.state) || !this.state.isLayoutLoaded || this.state.activeDesktopId === null) {
      return Promise.resolve();
    }
    const desktopId = this.state.activeDesktopId;
    const version = this.state.layoutVersion;
    const request: PlacementsSaveRequest = {
      clientId: this.deps.clientId,
      saveId: this.saveIds.mint(),
      baseUpdatedAt: this.state.layout.updated_at,
      placements: this.state.layout.placements,
    };
    const inFlight = this.deps.api
      .savePlacements(desktopId, request)
      .then((updatedAt) => {
        this.layoutSavesAnswered += 1;
        this.dispatch({ type: "layout_saved", desktopId, version, updatedAt });
      })
      .catch((error: unknown) => {
        if (error instanceof StalePlacementsSaveError) {
          // The shell holds a newer layout (an agent op, another window's save): it wins, and the
          // gestures this window had not saved yet go with it.
          console.warn(`[si] the layout of ${desktopId} moved under this window; taking the shell's`, error);
          return this.refetchLayout();
        }
        console.warn(`[si] could not save the layout of ${desktopId}`, error);
      })
      .finally(() => {
        this.saveInFlight = null;
      });
    this.saveInFlight = inFlight;
    return inFlight;
  }

  /** Take the shell's layout of the active desktop when it differs from the one this window holds. While the
   *  window is viewing a desktop that is not the viewer's own (the multiplayer spec, section 8.3), the layout
   *  shown is the desktop owner's -- their windows as they have them -- rather than this client's own. */
  async refetchLayout(): Promise<void> {
    this.syncViewingRefresh();
    const desktopId = this.state.activeDesktopId;
    if (desktopId === null) return;
    const sequence = ++this.layoutFetchSequence;
    const savesAnswered = this.layoutSavesAnswered;
    let layout: Layout;
    let viewport: PixelSize | null = null;
    try {
      if (this.viewedDesktop() !== null) {
        const owners = await this.deps.api.fetchOwnerPlacements(desktopId);
        layout = owners.layout;
        viewport = owners.viewport;
      } else {
        layout = await this.deps.api.fetchPlacements(desktopId, this.deps.clientId);
      }
    } catch (error) {
      console.warn(`[si] could not fetch the layout of ${desktopId}`, error);
      return;
    }
    if (sequence !== this.layoutFetchSequence || desktopId !== this.state.activeDesktopId) return;
    // One of this window's own saves was answered while the read was out, so the read may have been taken before
    // that save: its stamp differs from the one the save gave this window, and taking it as the shell's newer
    // layout would undo the gesture just saved (a window just restored would be minimized again). Read again.
    if (savesAnswered !== this.layoutSavesAnswered) return this.refetchLayout();
    // The size the owner arranged the desktop in comes with every read of their layout, so it follows their
    // window as the layout does; every branch below redraws, which lays the letterbox out at the new size.
    this.viewedViewport = viewport;
    // An unchanged stamp says the placements file did not move (this window's own save, or a broadcast that
    // carried nothing new for it): only the client's window paths, which change without moving the stamp, are
    // taken, and a gesture still waiting to be saved is kept rather than thrown away with a reload. A viewed
    // desktop's layout is reloaded whole on every answer instead: nothing this window holds of it is a gesture
    // worth keeping, and whatever slipped past the guards is reset by the next poll.
    const isViewing = this.viewedDesktop() !== null;
    if (!isViewing && this.state.isLayoutLoaded && layout.updated_at === this.state.layout.updated_at) {
      this.layoutLoadsRevision += 1;
      if (isSameWindowPaths(layout.window_paths, this.state.layout.window_paths)) {
        // Nothing to take, but the pages still follow: the shell handing back the paths this window already
        // holds is what confirms a page's own location report, so the page stops guarding the path it left.
        this.notifyListeners();
        return;
      }
      this.dispatch({ type: "window_paths_loaded", desktopId, windowPaths: layout.window_paths });
      return;
    }
    this.layoutLoadsRevision += 1;
    this.dispatch({ type: "layout_loaded", desktopId, layout });
    this.healSoloWindowOnFirstLoad();
  }

  /** A solo shell exists because its window is pulled out; the first layout it loads may say otherwise. A
   *  desktop window the chrome reopened (a relaunch, a reopen of the app, a backend retry) takes the layout as the
   *  truth at once: the window was brought back while it was away, and the report without it closes this
   *  window. A freshly torn-out one cannot: during a drag the desktop's shell writes the detach as the window
   *  goes out and that save is on its way while this shell boots, so a load that does not yet say it waits for
   *  the desktop's word (the broadcast's refetch is another load, which settles this). Only when no word comes
   *  within the grace (a detach whose save was refused) does this shell take its own existence as the truth
   *  and detach the window itself. Until then the report is held: one without the solo window would close this
   *  window. A later load that says the window is back is the desktop's word, and the chrome closes it. */
  private healSoloWindowOnFirstLoad(): void {
    if (!this.isSoloFirstLayoutPending || this.soloWindowId === null) return;
    const found = findWindow(this.state, this.soloWindowId);
    const isAttachedHere =
      found !== null &&
      found.desktop.id === this.state.activeDesktopId &&
      !placementOf(this.state.layout, this.soloWindowId).is_detached;
    if (!isAttachedHere || this.deps.isSoloReopened === true) {
      this.settleSoloFirstLoad();
      return;
    }
    if (this.soloHealTimer !== null) return;
    this.soloHealTimer = setTimeout(() => this.detachSoloWindowAfterGrace(), SOLO_HEAL_GRACE_MS);
  }

  /** The first load's question is answered (the layout says the window is out, or it is not here at all): the
   *  report the first load owed goes out. */
  private settleSoloFirstLoad(): void {
    this.isSoloFirstLayoutPending = false;
    if (this.soloHealTimer !== null) {
      clearTimeout(this.soloHealTimer);
      this.soloHealTimer = null;
    }
    this.reportDetachedWindows();
  }

  /** No load within the grace said the window is out: this shell's existence is the truth, and it writes it. */
  private detachSoloWindowAfterGrace(): void {
    this.soloHealTimer = null;
    if (!this.isSoloFirstLayoutPending || this.soloWindowId === null) return;
    this.isSoloFirstLayoutPending = false;
    this.dispatch({ type: "window_detached", windowId: this.soloWindowId });
    void this.flushPendingSave();
  }

  /** The move or resize of a window in progress, else null. */
  windowGesture(): MoveGesture | ResizeGesture | null {
    const gesture = this.gesture;
    return gesture !== null && (gesture.kind === "move" || gesture.kind === "resize") ? gesture : null;
  }

  /** The window a drag is moving, else null. */
  movingWindowId(): string | null {
    const gesture = this.gesture;
    return gesture !== null && gesture.kind === "move" ? gesture.windowId : null;
  }

  /** The frame a placement renders at while a gesture moves or resizes it, else its own. */
  gestureRectFor(windowId: string): PixelRect | null {
    const gesture = this.windowGesture();
    if (gesture === null || gesture.windowId !== windowId) return null;
    return gesture.currentRect;
  }

  /** The rectangle the desktop draws a window at now: the gesture's while one moves or resizes it, else
   *  its placement's. What a render positions the window by, and what the paint of a gesture writes
   *  onto it when the gesture ends or is cancelled, so the DOM already equals what the next render
   *  answers (a render diffs against the last render, not the DOM, and writes nothing it finds equal). */
  windowRect(windowId: string): PixelRect {
    return this.gestureRectFor(windowId) ?? this.renderedRect(placementOf(this.state.layout, windowId));
  }

  /** The rectangle the snap preview draws, or null when the drag is in no zone. */
  snapPreviewRect(): PixelRect | null {
    const gesture = this.gesture;
    if (gesture === null || gesture.kind !== "move" || gesture.zone === null) return null;
    return frameToPixels(snapFrame(gesture.zone), this.backdrop);
  }
}

/** What the notice that a visitor's desktop was deleted names: the deleted desktop, and the one the shell seeded
 *  in its place (not necessarily the one this client landed on: a deep link's desktop wins the landing). */
export interface ReplacedDesktop {
  readonly replacedName: string;
  readonly seededName: string;
}

/** The replaced desktop an arrival reports, when it does; the shell names the deleted desktop only alongside the
 *  one it seeded, so an answer with one but not the other reports nothing. */
export function replacedDesktopOf(arrival: ClientArrival | null): ReplacedDesktop | null {
  if (arrival === null || arrival.replaced_desktop_name === null || arrival.created_desktop === null) return null;
  return { replacedName: arrival.replaced_desktop_name, seededName: arrival.created_desktop.name };
}

/** The desktop a fresh window lands on: the deep link's when it exists, else the one the shell's arrival answer
 *  named when it exists, else the first; null with no desktops. */
export function chooseInitialDesktopId(
  desktops: readonly Desktop[],
  deepLinkDesktopId: string | null,
  arrivalDesktopId: string | null,
): string | null {
  if (desktops.length === 0) return null;
  const ids = new Set(desktops.map((desktop) => desktop.id));
  if (deepLinkDesktopId !== null && ids.has(deepLinkDesktopId)) return deepLinkDesktopId;
  if (arrivalDesktopId !== null && ids.has(arrivalDesktopId)) return arrivalDesktopId;
  return desktops[0].id;
}

/** What failed when a draft for ``purpose`` into ``appName``'s pinned window did, as a sentence stem: a chooser's
 *  request is named, since its dialog has closed and nothing on screen says what was asked. */
function draftWhatFailed(purpose: DraftPurpose, appName: string): string {
  switch (purpose) {
    case "page-draft":
      return `Couldn't put that into ${appName}`;
    case "avatar-request":
      return `Couldn't start the avatar request in ${appName}`;
    case "theme-request":
      return `Couldn't start the theme request in ${appName}`;
  }
}

/** The first app a refused relay names as not having taken the message, from the shell's answer; null with none. */
function undeliveredAppOf(error: unknown): string | null {
  const deliveries = describeRequestFailure(error).body?.deliveries;
  if (!Array.isArray(deliveries)) return null;
  for (const delivery of deliveries as unknown[]) {
    if (typeof delivery !== "object" || delivery === null) continue;
    const { app, detail } = delivery as { app?: unknown; detail?: unknown };
    if (typeof app === "string" && typeof detail === "string" && detail !== "") return app;
  }
  return null;
}

/** The windows a relay's ``show`` handlers put on screen. */
function shownWindowIds(relay: MessageRelay): string[] {
  return relay.deliveries.flatMap((delivery) => (delivery.window_id === null ? [] : [delivery.window_id]));
}
