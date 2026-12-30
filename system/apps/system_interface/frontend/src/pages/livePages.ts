/**
 * The live pages (desktop-interface plan section 6.4): one iframe per window per client, keyed
 * by window id, created when the window is first shown in this client and destroyed only when
 * the window closes or its desktop is deleted. A page is never re-parented (that reloads it):
 * a hidden page is parked out of the browser's rendering (``PARKED_TRANSFORM``), and so is a shown
 * page whose window the windows in front of it cover, which stays shown to the app contract. The
 * reconcile step positions each page over its window's content box (``placePage`` re-places one
 * page per pointer move of a drag or resize, with no redraw), in the same stacking context as the
 * window chrome so a window's edges and shield stay clickable over a cross-origin page. Every
 * page takes the pointer, so a wheel or a press over any window reaches its page; a touch client
 * keeps every page but the focused one inert. Every page is inert for the length of a press on a
 * handle, which is longer than the drag it may become: the pixels a press spends reaching the drag
 * threshold have to be ones the shell can see. A press into an unfocused window's page never
 * reaches the shell, so the shell raises that window when the document's focus lands in its frame
 * (``raiseWindowOfActiveFrame``).
 *
 * The shell side of the app contract lives here too: the handshake after every load, in answer to
 * a page's ``shell:capabilities``, on a desktop change, and to every page when the embedder's word
 * on Report a bug changes, ``shell:theme`` after every handshake and on every change of the theme the
 * shell wears, ``shell:shown`` and ``shell:hidden`` as visibility changes, the following rule
 * of plan section 4.6 after every desktops update and every layout load (``shell:navigate`` for a
 * page that declared navigation, a ``src`` reassignment otherwise; an independent window's page follows
 * this client's own stored path, which arrives with the layout), and the pages' own
 * ``shell:capabilities``, ``shell:location``, ``shell:focused``, ``shell:open``, ``shell:start-with-text``,
 * ``shell:ask-agent``, ``shell:message``, ``shell:open-link``, ``shell:show-coach-card``, ``shell:agent-working``,
 * ``shell:avatar-hold``, ``shell:avatar-flight`` (answered with ``shell:avatar-flight-taken``), ``shell:report-bug``,
 * ``shell:onboarding-activity``, and ``shell:content-height``, which the store draws a window whose app fits it to
 * its page by, together with the chrome height every reconcile measures around that window; and the tour's question
 * of where a page's control is (``shell:locate-tour-target``) and the page's answer (``shell:tour-target``). Messages
 * cross through ``relay.ts``.
 *
 * The phone layout mounts differently (plan-phone-interface.md): under the ``shown`` policy only the shown
 * window's page lives, laid over the whole host, plus the pages it keeps (the pinned chat window's, created
 * whether shown or not, since it is where a phone lands); every other page is destroyed rather than hidden, and a
 * window shown again gets a fresh page.
 *
 * While the overview is up (the multiplayer spec, section 8.2) the active desktop's pages, the minimized ones
 * included, are laid over the overview's tiles instead of the windows: each at the size its window renders at,
 * scaled down to its tile and inert, so the tile shows the page as it is.
 */

import {
  INPUT_REPORT_INTERVAL_MS,
  MAX_COACH_CARD_TEXT_LENGTH,
  SHELL_AGENT_WORKING,
  SHELL_ATTACH_FILES,
  SHELL_AVATAR_FLIGHT,
  SHELL_AVATAR_FLIGHT_TAKEN,
  SHELL_AVATAR_HOLD,
  SHELL_FILES_ATTACHED,
  SHELL_FIRST_CONVERSATION_STEP,
  SHELL_ASK_AGENT,
  SHELL_ASK_AGENT_RESULT,
  SHELL_CAPABILITIES,
  SHELL_CLOSE_REQUEST,
  SHELL_CONTENT_HEIGHT,
  SHELL_DRAFT_TEXT,
  SHELL_FOCUSED,
  SHELL_HANDSHAKE,
  SHELL_HIDDEN,
  SHELL_INPUT,
  SHELL_LOCATION,
  SHELL_MESSAGE,
  SHELL_NAVIGATE,
  SHELL_OPEN,
  SHELL_OPEN_LINK,
  SHELL_REPORT_BUG,
  SHELL_SHOWN,
  SHELL_SHOW_COACH_CARD,
  SHELL_KEYBINDINGS_CHANGED,
  SHELL_THEME,
  SHELL_ONBOARDING_ACTIVITY,
  SHELL_START_TOUR,
  SHELL_START_WITH_TEXT,
  SHELL_START_WITH_TEXT_RESULT,
  SHELL_LOCATE_TOUR_TARGET,
  SHELL_TOUR_TARGET,
  SHELL_TOUR_TARGETS,
  boxInFramingViewport,
  coachCardPlaceOf,
  pageBoxOf,
  reportedFailureOf,
} from "@imbue/workspace-ui/src/app_contract";
import type {
  AskDelivery,
  PageBox,
  ShellCoachCardPlace,
  ShellTourTarget,
  ShownFailure,
  StartOutcome,
} from "@imbue/workspace-ui/src/app_contract";
import { isEditableElement } from "@imbue/workspace-ui/src/element_reference";
import { DEFAULT_WHAT_FAILED, fallbackSentence, type RetryMeans } from "@imbue/workspace-ui/src/models/failure";
import { requestFrameFocus } from "@imbue/workspace-ui/src/terminalFocus";
import { viewportRect } from "../geometry/frames";
import type { PixelRect } from "../geometry/frames";
import { isPageCovered } from "../geometry/occlusion";
import type { FrontWindow } from "../geometry/occlusion";
import { OVERVIEW_PAGE_Z_INDEX, windowPageZIndex } from "../geometry/stacking";
import type { WindowArrival } from "../model/avatarVisit";
import { pageActivityOf } from "../model/onboardingActivity";
import { windowPageUrl } from "../model/pageUrl";
import { workspaceColorFor } from "../model/themes";
import { notePageInput, noteReachedFocus } from "../model/Presence";
import type { AppRecord, Desktop, WindowRecord } from "../model/records";
import { navigationsToFollow } from "../reducers/following";
import type { PageReport } from "../reducers/following";
import {
  activeDesktop,
  activeFocusedWindowId,
  activePlacements,
  appByName,
  effectiveWindow,
  effectiveWindowTitle,
  findWindow,
  isAppShownStopped,
} from "../reducers/desktopState";
import type { DesktopState } from "../reducers/desktopState";
import { sendToChildFrame, setChildFrameMessageHandler } from "../relay";
import type { DesktopStore, EmbedderMessage, PageDriver } from "../store/DesktopStore";
import {
  currentTheme,
  isCurrentThemeRemembered,
  onThemeChanged,
  type ThemeRef,
} from "@imbue/workspace-ui/src/themes/themeClient";
import { STANDARD_THEME_ID } from "@imbue/workspace-ui/src/themes/themeBoot";

export const LIVE_PAGE_ATTRIBUTE = "data-live-page";
/** The element of a window's chrome the page is laid over. */
export const WINDOW_CONTENT_ATTRIBUTE = "data-window-content";
/** The element of a window's chrome that carries its id; the gestures bind by it too. */
export const WINDOW_ID_ATTRIBUTE = "data-window-id";
/** The backdrop's root, which carries the active desktop's id: every content box a page lies over (a window's
 *  chrome inside the desktop's stage, an overview tile outside it) is somewhere under it. */
export const DESKTOP_ROOT_ATTRIBUTE = "data-desktop-id";

// App pages are cross-origin iframes (each app owns its own origin), so allow-same-origin only
// lets the framed app be a normal page on ITS origin; it grants nothing on the shell's. An app
// page may open links in real tabs, download files, and raise modals, and lock the pointer for a
// relative-motion program on the Screen, none of which a sandboxed frame may do without these;
// every page gets them, since the shell does not know which apps need which.
export const PAGE_FRAME_SANDBOX =
  "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads " +
  "allow-modals allow-pointer-lock";
// Lets embedded apps (the Screen's viewer) reach the user's clipboard, and ask for Fullscreen-API fullscreen,
// which the Imbue Studio chrome's immersive mode needs delegated down every frame on the way (the Screen
// integration spec, section 5.5).
export const PAGE_FRAME_ALLOW = "clipboard-read; clipboard-write; fullscreen";

/** What ``app``'s frames may do: the grant every page gets, plus, for an app whose manifest says its pages listen
 *  (the chat's dictation), the microphone and the screen wake lock that keeps a phone awake while they do, which
 *  no other app's frame is handed. */
export function pageFrameAllow(app: AppRecord): string {
  return app.uses_microphone ? `${PAGE_FRAME_ALLOW}; microphone; screen-wake-lock` : PAGE_FRAME_ALLOW;
}
// The page's bottom corners follow the chrome's rounding, which a fullscreen window has none of.
const PAGE_CORNERS_CLASS = "rounded-b-(--desk-window-radius)";
// The shell's WindowTitle rule (contracts.md section 1, ``shell/primitives.py``): a longer title is
// refused with a 400, which would leave the whole report, path included, unstored.
export const MAX_WINDOW_TITLE_LENGTH = 256;

/** How often the watcher reads which frame holds the document's focus. */
export const FOCUS_WATCH_INTERVAL_MS = 100;

/** How many watcher ticks after the shell posts a page a message it may answer by taking the focus (``shell:shown``,
 *  ``ttyd-focus``) a focus landing in the page is taken for that answer, and no press. */
export const SHELL_PROMPT_SETTLE_TICKS = 2;

/** How many watcher ticks after the watcher raises a window it raises no other, so pages that take the focus back
 *  when they lose it do not turn every press into a fight over the stack. */
export const WATCHER_RAISE_HOLD_TICKS = 3;

/** How many watcher ticks after the shell answers a show of its own (``leaveKeyboardWhileShowing``) a layout that
 *  puts the shown window in front is still taken for that show. */
export const OWN_SHOW_SETTLE_TICKS = 50;

/** On a page's box while its window comes on screen by itself: ``held`` or ``sliding`` (style.css). */
const PAGE_ARRIVAL_ATTRIBUTE = "data-page-arrival";

// A parked page is moved far out of the viewport, where browsers stop rendering a cross-origin frame, and made
// invisible, which keeps it out of clicks, focus, find-in-page and the accessibility tree. Unlike ``display: none``,
// it keeps the page's size, layout and scroll.
const PARKED_TRANSFORM = "translateX(-100000px)";
/** How often a hand-over of files is sent again while its page has not answered, and how many times in all: ten
 *  seconds, which covers a page that is loading. */
const ATTACH_FILES_INTERVAL_MS = 500;
const ATTACH_FILES_SENDS = 20;

function isPositiveNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

/** The `shell:theme` payload (workspace-themes plan section 5.3): a theme the shell wears without remembering it
 *  is a preview, which the page wears without remembering either. `workspaceColor` is the revision of the workspace
 *  colour's keys the theme wears, "" when it takes none, null before the catalog has named one. */
function themeMessage(
  theme: ThemeRef,
  isRemembered: boolean,
  workspaceColor: string | null,
): {
  readonly theme: string;
  readonly revision: string;
  readonly isPreview: boolean;
  readonly workspaceColor: string | null;
} {
  return { theme: theme.id, revision: theme.revision, isPreview: !isRemembered, workspaceColor };
}

/** Stops the started layer hearing theme changes: the newest layer takes this seat, as it takes the store's
 *  page-driver seat, so a layer replaced by another (a switch to the phone layout) is let go. */
let stopFollowingTheme: (() => void) | null = null;
/** Stops the started layer watching focus land in a frame, for the same reason. */
let stopWatchingFrameFocus: (() => void) | null = null;

interface LivePage {
  readonly windowId: string;
  readonly app: string;
  readonly wrapper: HTMLElement;
  readonly frame: HTMLIFrameElement;
  /** Whether the frame was handed the microphone (``pageFrameAllow``), when it was created. */
  readonly isMicrophoneHandedOn: boolean;
  /** The path the page last reported, or was last pointed at. */
  lastReportedPath: string;
  /** A report of the page's own the shell has not yet shown in a desktops update: the path the page left
   *  (``fromPath``, a stored record still naming it is stale) and the path it reported. */
  pendingReport: { readonly fromPath: string; readonly path: string } | null;
  isNavigationCapable: boolean;
  /** Whether the page owns the close chord: it gets ``shell:close-request`` and its window stays open. */
  isCloseChordCapable: boolean;
  /** Whether the page has sent ``shell:capabilities`` since its load: it binds the contract and reports its own
   *  input, so focus landing in it says nothing more (the app-usage-signals spec, section 6.4). */
  hasCapabilities: boolean;
  /** When focus landing in the page was last reported, for the throttle; 0 before any. */
  lastFocusReportedAt: number;
  /** When focus that reached the page unprompted was last reported, throttled apart from the rest so a raise just
   *  reported never hides the reach after it; 0 before any. */
  lastReachReportedAt: number;
  /** The watcher tick the shell last posted the page, with no landing waiting in it, a message it may answer by
   *  taking the focus in; null before any. */
  lastFocusPromptTick: number | null;
  /** The desktop the page was last introduced to; null before its first load. */
  greetedDesktopId: string | null;
  /** Whether the last handshake said the window was being viewed on somebody else's desktop. */
  greetedIsViewing: boolean;
  /** Whether the page's last ``shell:agent-working`` since its load said an agent is working in it. */
  isAgentWorking: boolean;
  /** Whether the page's last ``shell:avatar-hold`` since its load said it holds the avatar out of sight. */
  isAvatarHeld: boolean;
  /** The page's last ``shell:first-conversation-step`` since its load: whether the workspace's first conversation
   *  is still following its script, and whether that conversation asked for the tour. Null while it has said none,
   *  which is not the same as saying the conversation is over. */
  firstConversationStep: { readonly isPending: boolean; readonly isTourAsked: boolean } | null;
  lastSentVisibility: boolean | null;
  /** Whether the page is hidden because its app is stopped; it reloads once the app runs again. */
  isHeldForStop: boolean;
  /** Hidden from the user and told so (``shell:hidden``). */
  isHidden: boolean;
  /** Shown, but behind the windows in front of it, so parked without telling the page. */
  isCovered: boolean;
}

/** A page the desktop's reconcile shows, once it knows which pages the windows in front cover. */
interface ShownPage {
  readonly page: LivePage;
  readonly box: HostRect;
  readonly stackIndex: number;
  readonly isInteractive: boolean;
}

/** A window whose chrome the desktop draws, back to front: what may cover the pages behind it. */
interface DrawnWindow {
  readonly windowId: string;
  /** Whether the stopped-app placeholder fills its content area. */
  readonly isPlaceholderShown: boolean;
  /** Whether a title bar sits above its content area: a fullscreen window has none. */
  readonly hasTitleBar: boolean;
}

export interface LivePagesOptions {
  /** The shell document's host and protocol, which every page URL derives from. */
  readonly host: string;
  readonly protocol: string;
  /** Shows a page's coach card: its words under a control of the Imbue Studio chrome, or said by the agent's avatar
   *  (``shell:show-coach-card``). */
  readonly showCoachCard: (text: string, place: ShellCoachCardPlace) => void;
  /** Told whether the last ``shell:agent-working`` of any page the layer holds says an agent is working: when a
   *  page's report changes, when a page that said so loads again or goes away, and when the layer starts or stops. */
  readonly notePagesAgentWorking: (isWorking: boolean) => void;
  /** Told whether the last ``shell:avatar-hold`` of any page the layer holds says it holds the avatar out of sight,
   *  at the same moments. */
  readonly notePagesAvatarHeld: (isHeld: boolean) => void;
  /** Flies the agent's character a page draws in ``from`` (the shell's viewport pixels) into the avatar
   *  (``shell:avatar-flight``); whether it took the flight. */
  readonly flyAvatar: (from: PageBox) => boolean;
  /** Told whether the last ``shell:first-conversation-step`` of any page the layer holds says the workspace's first
   *  conversation is still following its script, and whether any says it asked for the tour, at the same moments.
   *  ``isSaidByPage`` is whether a page's own report brought the answer, rather than a report dropped with its
   *  page. */
  readonly notePagesFirstConversationPending: (
    isPending: boolean,
    isSaidByPage: boolean,
    isTourAsked: boolean,
  ) => void;
  /** Starts the show-around tour from its first card (``shell:start-tour``). */
  readonly startTour: () => void;
  /** How the window is coming on screen, as its chrome was last drawn: its page is held unseen or fades in with it.
   *  Null for a window simply drawn. */
  readonly windowArrivalOf: (windowId: string) => WindowArrival | null;
  /** Told where the page of window ``windowId`` says its control ``target`` is (``shell:tour-target``), in the page's
   *  own viewport, or that it shows none (null). */
  readonly noteTourTarget: (windowId: string, target: ShellTourTarget, box: PageBox | null) => void;
}

/** The phone's pages: the shown window's, and the ones it keeps beside it. */
export type ShownMountPolicy = {
  readonly kind: "shown";
  readonly windowId: string | null;
  readonly alsoKeep: readonly string[];
};

/** Which pages live: every page of the desktop's windows, or the phone's shown page and the ones it keeps. */
export type MountPolicy = { readonly kind: "all" } | ShownMountPolicy;

/** The overview's tiles (the multiplayer spec, section 8.2): how far each tile scales its window down. */
export interface OverviewPresentation {
  /** The scale the tile of ``windowId`` draws its page at, or null for a window the overview has no tile for; a
   *  scale that is not positive (a grid no tile fits) hides the page as no tile does. */
  readonly scaleOf: (windowId: string) => number | null;
}

/** A show the shell is doing by itself: the apps whose windows it may show, the windows it put on screen once the
 *  shell has answered (null until then), and the last tick a layout putting one of them in front is taken for it
 *  (null until the answer). */
interface OwnShow {
  readonly apps: ReadonlySet<string>;
  windowIds: ReadonlySet<string> | null;
  lastTick: number | null;
}

/** A pixel box relative to the pages' host. */
interface HostRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export class LivePagesLayer implements PageDriver {
  private readonly pages = new Map<string, LivePage>();
  /** The hand-overs of files still waiting for their page's answer, by id. */
  private readonly fileHandOvers = new Map<string, { readonly windowId: string; readonly taken: () => void }>();
  private isGestureActive = false;
  /** The window a tear-out drag has pulled past the viewport: its page is hidden until the drag comes back
   *  inside or ends (the pull-out-window spec). */
  private tornOutWindowId: string | null = null;
  private lastFocusedWindowId: string | null = null;
  /** The windows the store has focused since the last reconcile, other than the one that reconcile focused. The
   *  reconcile sees only where the focus ended up, and a window raised and covered again between two redraws (a
   *  press into its page whose click has the shell raise another window) can still hold the document's focus. */
  private readonly passedFocusWindowIds = new Set<string>();
  /** The show the shell is doing by itself, until the layout that puts its window in front has been reconciled. */
  private ownShow: OwnShow | null = null;
  /** The window whose page kept the keyboard as a show of the shell's own put another window in front of it, for as
   *  long as its frame holds the document's focus: the focus being there is no press to raise it for. */
  private keptKeyboardWindowId: string | null = null;
  /** The store's layout loads revision as the last reconcile saw it. */
  private focusedLayoutLoadsRevision = 0;
  /** Drops the ``ttyd-focus`` posts still pending for the window last focused. */
  private cancelFrameFocus: () => void = () => undefined;
  /** Lets go of what ``start`` took hold of. */
  private stopStarted: () => void = () => undefined;
  /** The ticks the watcher has run. */
  private watchedTicks = 0;
  /** The tick the watcher last raised a window in; null before any. */
  private lastWatcherRaiseTick: number | null = null;
  /** The page whose landing the window's blur took for an answer to a prompt: the next tick hands its focus back. */
  private pageToHandBack: LivePage | null = null;
  /** The shell's desktops revision the pages last followed: a linked window's stored path changes only with it. */
  private followedDesktopsRevision = 0;
  /** The shell's layout revision the pages last followed: an independent window's stored path arrives with it. */
  private followedLayoutLoadsRevision = 0;
  private mountPolicy: MountPolicy = { kind: "all" };
  /** The overview's tiles while it is up, else null. */
  private overview: OverviewPresentation | null = null;
  /** This load of the shell, in every handshake: a page settles the requests it is still waiting on only when a
   *  handshake names another load (the shell started again and forgot them). */
  private readonly shellId = Array.from(crypto.getRandomValues(new Uint32Array(2)), (part) =>
    part.toString(16).padStart(8, "0"),
  ).join("");

  constructor(
    private readonly host: HTMLElement,
    private readonly store: DesktopStore,
    private readonly options: LivePagesOptions,
  ) {}

  /** Register the contract handlers and take the store's page-driver seat. */
  start(): void {
    setChildFrameMessageHandler(SHELL_CAPABILITIES, (frame, payload) => this.takeCapabilities(frame, payload));
    setChildFrameMessageHandler(SHELL_LOCATION, (frame, payload) => this.takeLocation(frame, payload));
    setChildFrameMessageHandler(SHELL_FOCUSED, (frame) => this.takeFocused(frame));
    // Input inside an app's frame never bubbles to the shell's window, so the pages report it (the multiplayer
    // spec, section 4.3): the heartbeat's activity reads it as this client's own, and carries the window.
    setChildFrameMessageHandler(SHELL_INPUT, (frame) => this.takeInput(frame));
    setChildFrameMessageHandler(SHELL_OPEN, (frame, payload) => this.takeOpen(frame, payload));
    setChildFrameMessageHandler(SHELL_START_WITH_TEXT, (frame, payload) => this.takeStartWithText(frame, payload));
    setChildFrameMessageHandler(SHELL_ASK_AGENT, (frame, payload) => this.takeAskAgent(frame, payload));
    setChildFrameMessageHandler(SHELL_DRAFT_TEXT, (frame, payload) => this.takeDraftText(frame, payload));
    setChildFrameMessageHandler(SHELL_MESSAGE, (frame, payload) => this.takeMessage(frame, payload));
    setChildFrameMessageHandler(SHELL_OPEN_LINK, (frame, payload) => this.takeOpenLink(frame, payload));
    setChildFrameMessageHandler(SHELL_REPORT_BUG, (frame, payload) => this.takeReportBug(frame, payload));
    setChildFrameMessageHandler(SHELL_SHOW_COACH_CARD, (frame, payload) => this.takeShowCoachCard(frame, payload));
    setChildFrameMessageHandler(SHELL_AGENT_WORKING, (frame, payload) => this.takeAgentWorking(frame, payload));
    setChildFrameMessageHandler(SHELL_AVATAR_HOLD, (frame, payload) => this.takeAvatarHold(frame, payload));
    setChildFrameMessageHandler(SHELL_AVATAR_FLIGHT, (frame, payload) => this.takeAvatarFlight(frame, payload));
    setChildFrameMessageHandler(SHELL_FIRST_CONVERSATION_STEP, (frame, payload) =>
      this.takeFirstConversationStep(frame, payload),
    );
    setChildFrameMessageHandler(SHELL_FILES_ATTACHED, (frame, payload) => this.takeFilesAttached(frame, payload));
    setChildFrameMessageHandler(SHELL_START_TOUR, (frame) => this.takeStartTour(frame));
    setChildFrameMessageHandler(SHELL_ONBOARDING_ACTIVITY, (frame, payload) =>
      this.takeOnboardingActivity(frame, payload),
    );
    setChildFrameMessageHandler(SHELL_CONTENT_HEIGHT, (frame, payload) => this.takeContentHeight(frame, payload));
    setChildFrameMessageHandler(SHELL_TOUR_TARGET, (frame, payload) => this.takeTourTarget(frame, payload));
    // The newest layer takes these seats too: whatever the pages of a layer it replaces said went with them.
    this.tellPagesAgentWorking();
    this.tellPagesAvatarHeld();
    this.tellPagesFirstConversationPending(false);
    // Focusable, so the shell has somewhere of its own to put the document's focus (``takeFocusFromOtherPages``).
    this.host.tabIndex = -1;
    this.store.setPageDriver(this);
    stopFollowingTheme?.();
    const stopFollowingPageTheme = onThemeChanged((theme, isRemembered) => this.sendTheme(theme, isRemembered));
    // The workspace colour can change while the theme stays (a colour picked in Imbue Studio arrives in a new
    // catalog): every page is told again when the keys it would be sent change.
    let sentWorkspaceColors = this.workspaceColorsSent();
    const stopFollowingWorkspaceColor = this.store.onShownThemeChanged(() => {
      const workspaceColors = this.workspaceColorsSent();
      if (workspaceColors === sentWorkspaceColors) return;
      sentWorkspaceColors = workspaceColors;
      this.sendTheme(currentTheme(), isCurrentThemeRemembered());
    });
    const stopFollowing = (): void => {
      stopFollowingPageTheme();
      stopFollowingWorkspaceColor();
    };
    stopFollowingTheme = stopFollowing;
    // The window loses focus when it lands in a frame: for a page that binds no contract, the one sign a person
    // reached its window (the app-usage-signals spec, section 6.4).
    stopWatchingFrameFocus?.();
    const onWindowBlur = (): void => {
      this.noteFocusLandingInActiveFrame();
      this.raiseWindowOfActiveFrame(false);
    };
    window.addEventListener("blur", onWindowBlur);
    // A focus move from one frame to another fires no event on this document, so a timer reads it too.
    const watchTimer = setInterval(() => {
      this.watchedTicks += 1;
      this.forgetSettledKeyboardHolds();
      this.raiseWindowOfActiveFrame(true);
      this.pageToHandBack = null;
    }, FOCUS_WATCH_INTERVAL_MS);
    const stopNotingPassedFocus = this.store.subscribe(() => this.notePassedFocus());
    const stopWatching = (): void => {
      window.removeEventListener("blur", onWindowBlur);
      clearInterval(watchTimer);
      stopNotingPassedFocus();
      this.cancelFrameFocus();
    };
    stopWatchingFrameFocus = stopWatching;
    this.stopStarted = () => {
      stopFollowing();
      stopWatching();
    };
  }

  /** Stop hearing theme changes and watching focus land in a frame, once the layer's view is gone: the watcher is
   *  a timer, and would go on reading a document that is no longer there. The pages went with the view, and what
   *  they said that the layer keeps with them. */
  stop(): void {
    this.stopStarted();
    for (const page of this.pages.values()) this.forgetPageReports(page);
  }

  /** Set which pages live; applied by the next reconcile. */
  setMountPolicy(policy: MountPolicy): void {
    this.mountPolicy = policy;
  }

  /** Lay the active desktop's pages over the overview's tiles (or back over their windows, for null); applied by
   *  the next reconcile. */
  setOverview(overview: OverviewPresentation | null): void {
    this.overview = overview;
  }

  /** Whether a window's page has been created in this client. */
  hasPage(windowId: string): boolean {
    return this.pages.has(windowId);
  }

  /** Ask the page of window ``windowId`` where its control ``target`` is (``shell:locate-tour-target``); its answer
   *  goes to ``noteTourTarget``. Nothing is asked of a window with no page in this client. */
  locateTourTarget(windowId: string, target: ShellTourTarget): void {
    const page = this.pages.get(windowId);
    if (page !== undefined) sendToChildFrame(page.frame, SHELL_LOCATE_TOUR_TARGET, { target });
  }

  /** Where ``box``, a box in the viewport of window ``windowId``'s page, is in this document's viewport, or null when
   *  that page is not on screen here (no page, hidden, behind the windows in front of it, or not laid out) or the box
   *  lies outside it. The page's frame may be drawn scaled (an overview tile), so the box is scaled with it. */
  pageBoxOnScreen(windowId: string, box: PageBox): PageBox | null {
    const page = this.pages.get(windowId);
    if (page === undefined || page.isHidden || page.isCovered || page.frame.offsetWidth === 0) return null;
    const frameBox = page.frame.getBoundingClientRect();
    const onScreen = boxInFramingViewport(box, page.frame);
    const isInsideFrame =
      onScreen.left >= frameBox.left &&
      onScreen.top >= frameBox.top &&
      onScreen.left + onScreen.width <= frameBox.left + frameBox.width &&
      onScreen.top + onScreen.height <= frameBox.top + frameBox.height;
    return isInsideFrame ? onScreen : null;
  }

  /** Take the document's focus back from any page other than ``windowId``'s (null: from every page) that holds
   *  it. Left in that page, the focus would come back to it with the chrome window's (a tear-out drag returning,
   *  a switch to another application and back), and the page would report it and be raised over the window the
   *  user chose. */
  takeFocusFromOtherPages(windowId: string | null): void {
    const page = this.activePage();
    if (page === undefined || page.windowId === windowId) return;
    this.host.focus({ preventScroll: true });
  }

  /** The shell is showing a page by itself, nobody having asked, in a window of one of ``apps`` (``shown`` settles
   *  with the windows that show it). Until the layout that puts one of those windows in front has been reconciled,
   *  a layout that brings it in front leaves the keyboard where it is when another window's page or a field of the
   *  shell's own holds it: whoever is typing keeps typing, and the window shown stands in front all the same. */
  leaveKeyboardWhileShowing(apps: ReadonlySet<string>, shown: Promise<readonly string[]>): void {
    const show: OwnShow = { apps, windowIds: null, lastTick: null };
    this.ownShow = show;
    shown.then(
      (windowIds) => {
        if (this.ownShow !== show) return;
        const isSettled =
          windowIds.length === 0 ||
          (this.lastFocusedWindowId !== null && windowIds.includes(this.lastFocusedWindowId));
        if (isSettled) {
          this.ownShow = null;
          return;
        }
        show.windowIds = new Set(windowIds);
        show.lastTick = this.watchedTicks + OWN_SHOW_SETTLE_TICKS;
      },
      () => {
        if (this.ownShow === show) this.ownShow = null;
      },
    );
  }

  /** Drop a show of the shell's own whose layout never came in time, and the keyboard kept from one once the focus
   *  has left that page. */
  private forgetSettledKeyboardHolds(): void {
    if (this.ownShow?.lastTick != null && this.watchedTicks > this.ownShow.lastTick) this.ownShow = null;
    if (this.keptKeyboardWindowId !== null && this.activePage()?.windowId !== this.keptKeyboardWindowId) {
      this.keptKeyboardWindowId = null;
    }
  }

  /** Make every page inert for the length of a press on a handle (the drag it may become begins
   *  partway through), and give the pages their pointer back after. */
  setGestureActive(isActive: boolean): void {
    if (this.isGestureActive === isActive) return;
    this.isGestureActive = isActive;
    this.reconcile();
  }

  /** Hide the page of the window a tear-out drag is pulling out (the chrome shows it elsewhere), or show it
   *  again: the per-move step of that drag, which redraws nothing. */
  setTornOutWindow(windowId: string | null): void {
    if (this.tornOutWindowId === windowId) return;
    this.tornOutWindowId = windowId;
    this.reconcile();
  }

  reload(windowId: string): void {
    const page = this.pages.get(windowId);
    if (page !== undefined) this.reloadPage(page);
  }

  reloadApp(appName: string): void {
    for (const page of this.pages.values()) {
      if (page.app === appName) this.reloadPage(page);
    }
  }

  resendTheme(appName: string): void {
    for (const page of this.pages.values()) {
      if (page.app === appName && page.greetedDesktopId !== null) {
        sendToChildFrame(
          page.frame,
          SHELL_THEME,
          this.themeMessageFor(page, currentTheme(), isCurrentThemeRemembered()),
        );
      }
    }
  }

  /** The theme a page is sent: the standard one, which puts nothing on the page, for an app whose theming is off;
   *  and the workspace colour's keys that theme wears. */
  private themeMessageFor(page: LivePage, theme: ThemeRef, isRemembered: boolean): ReturnType<typeof themeMessage> {
    const isThemingOff = appByName(this.store.getState(), page.app)?.theming === "off";
    const sent = isThemingOff ? { id: STANDARD_THEME_ID, revision: "" } : theme;
    return themeMessage(sent, isRemembered, workspaceColorFor(this.store.getThemeCatalog(), sent.id));
  }

  /** The workspace colour revisions pages are sent now: for the theme the shell wears, and for the standard one an
   *  app whose theming is off is sent. */
  private workspaceColorsSent(): string {
    const catalog = this.store.getThemeCatalog();
    return JSON.stringify([
      workspaceColorFor(catalog, currentTheme().id),
      workspaceColorFor(catalog, STANDARD_THEME_ID),
    ]);
  }

  /** Reload a page at its window's stored path (the page may have moved since it was first pointed). */
  private reloadPage(page: LivePage): void {
    const state = this.store.getState();
    const found = findWindow(state, page.windowId);
    const app = found === null ? undefined : appByName(state, found.window.app);
    if (found === null || app === undefined) return;
    this.pointPageAt(page, app, this.pathSeen(page, found, state));
  }

  /** Whether the layout holds this client's own path for the window: an independent window's arrives with its
   *  desktop's layout, so it is known only while that desktop is the active one and the layout has loaded. */
  private isOwnPathKnown(found: { window: WindowRecord; desktop: Desktop }, state: DesktopState): boolean {
    return found.desktop.id === state.activeDesktopId && state.isLayoutLoaded;
  }

  /** The path this client's page of the window is at: a linked window's shared record, an independent window's
   *  own stored path when it is known, else where the layer last put or saw the page. */
  private pathSeen(page: LivePage, found: { window: WindowRecord; desktop: Desktop }, state: DesktopState): string {
    if (found.window.scope === "independent" && !this.isOwnPathKnown(found, state)) return page.lastReportedPath;
    return effectiveWindow(state, found.window).path;
  }

  /** Point the frame at the app's page for ``path`` (cross-origin, so a reload is a ``src`` reassignment). */
  private pointPageAt(page: LivePage, app: AppRecord, path: string): void {
    page.lastReportedPath = path;
    page.frame.setAttribute("src", windowPageUrl(app, path, this.options.host, this.options.protocol));
  }

  greetAll(): void {
    for (const page of this.pages.values()) {
      if (page.greetedDesktopId !== null) this.greet(page);
    }
  }

  /**
   * Ask the page of ``windowId`` to take the keyboard, whether or not its window was just raised: for something the
   * shell put into the page (a draft) that the person will go on typing into. A page with nowhere to put the
   * keyboard ignores it, as does a window with no page.
   */
  focusPage(windowId: string): void {
    const page = this.pages.get(windowId);
    if (page === undefined) return;
    this.cancelFrameFocus();
    this.cancelFrameFocus = requestFrameFocus(page.wrapper, {
      onPosted: () => {
        page.lastFocusPromptTick = this.watchedTicks;
      },
    });
  }

  /**
   * Hand ``files`` to the page of ``windowId`` to attach to what it is composing (``shell:attach-files``). The page
   * may not be ready for them yet (it is still loading, or still moving to the chat a draft went to), so the
   * hand-over is sent again until the page says it took them; false when it never does, or the window has no page.
   */
  attachFiles(windowId: string, files: readonly File[]): Promise<boolean> {
    const id = crypto.randomUUID();
    return new Promise((resolve) => {
      let sendsLeft = ATTACH_FILES_SENDS;
      const settle = (isTaken: boolean): void => {
        window.clearInterval(timer);
        this.fileHandOvers.delete(id);
        resolve(isTaken);
      };
      const send = (): void => {
        const page = this.pages.get(windowId);
        if (page === undefined || sendsLeft === 0) return settle(false);
        sendsLeft -= 1;
        sendToChildFrame(page.frame, SHELL_ATTACH_FILES, { id, files: [...files] });
      };
      const timer = window.setInterval(send, ATTACH_FILES_INTERVAL_MS);
      this.fileHandOvers.set(id, { windowId, taken: () => settle(true) });
      send();
    });
  }

  /** A page's ``shell:files-attached``: the hand-over it names is done, when it came from the page it went to. */
  private takeFilesAttached(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const handOver = typeof payload.id === "string" ? this.fileHandOvers.get(payload.id) : undefined;
    if (handOver !== undefined && this.pageOfFrame(frame)?.windowId === handOver.windowId) handOver.taken();
  }

  requestClose(windowId: string): void {
    const page = this.pages.get(windowId);
    if (page !== undefined) sendToChildFrame(page.frame, SHELL_CLOSE_REQUEST);
  }

  ownsCloseChord(windowId: string): boolean {
    return this.pages.get(windowId)?.isCloseChordCapable === true;
  }

  /** Put one shown page over its window's content box as it is now, leaving its stacking and
   *  interactivity alone: the per-move step of a drag or resize, which redraws nothing. While the
   *  overview is up the box is a tile's, and the page keeps the tile's scale. */
  placePage(windowId: string): void {
    const page = this.pages.get(windowId);
    if (page === undefined || !this.isShown(page)) return;
    const box = this.contentBox(windowId);
    if (box === null) return;
    if (this.overview === null) {
      this.position(page, box);
      return;
    }
    const scale = this.overview.scaleOf(windowId);
    if (scale !== null && scale > 0) this.showScaled(page, box, scale);
  }

  /**
   * Put every page where its window is. Run after each redraw, once the window chrome is in the
   * DOM to measure: pages of the active desktop's shown windows are created and positioned; the
   * rest are hidden; a page whose window is gone from every desktop is destroyed; and every page
   * follows its window's path.
   */
  reconcile(): void {
    const state = this.store.getState();
    const windowsById = new Map<string, { window: WindowRecord; desktop: Desktop }>();
    for (const desktop of state.desktops) {
      for (const window of desktop.windows) windowsById.set(window.id, { window, desktop });
    }
    for (const [windowId, page] of [...this.pages]) {
      if (!windowsById.has(windowId)) this.destroy(page);
    }

    const soloWindowId = this.store.getSoloWindowId();
    if (soloWindowId !== null) {
      this.reconcileSolo(soloWindowId, windowsById);
      return;
    }
    const policy = this.mountPolicy;
    if (policy.kind === "shown") {
      this.reconcileShown(policy.windowId, policy.alsoKeep, windowsById);
      return;
    }
    if (this.overview !== null) {
      this.reconcileOverview(this.overview, windowsById);
      return;
    }

    const desktop = activeDesktop(state);
    const placements = desktop === null ? [] : activePlacements(state);
    const focused = activeFocusedWindowId(state);
    // A viewed desktop is read-only (the multiplayer spec, section 8.3): every page on it is inert, the way the
    // overview's tiles are, so the owner's windows can be looked at but not typed into.
    const isViewing = this.store.viewedDesktop() !== null;
    const shownIds = new Set<string>();
    const shown: ShownPage[] = [];
    const drawn: DrawnWindow[] = [];
    placements.forEach((placement, index) => {
      const found = windowsById.get(placement.window_id);
      if (found === undefined || desktop === null) return;
      // A minimized window has no chrome to lie under: its page is hidden until it is restored.
      if (placement.is_minimized) return;
      // A pulled-out window's page is shown in the chrome's own desktop window; one being pulled out right now
      // is already drawn there under the cursor.
      if (placement.is_detached || placement.window_id === this.tornOutWindowId) return;
      const { window } = found;
      const app = appByName(state, window.app);
      drawn.push({
        windowId: window.id,
        isPlaceholderShown: isAppShownStopped(state, app),
        hasTitleBar: placement.state !== "FULLSCREEN",
      });
      if (app === undefined) return;
      const page = this.pages.get(window.id) ?? this.create(window, app);
      shownIds.add(window.id);
      if (!this.prepareShownPage(page, app)) return;
      const box = this.contentBox(window.id);
      if (box === null) {
        this.hide(page);
        return;
      }
      page.wrapper.classList.toggle(PAGE_CORNERS_CLASS, placement.state !== "FULLSCREEN");
      // Not only while normal: the chrome is drawn alike in every state but fullscreen, and a drag that un-snaps
      // a maximized or snapped window carries it at its page's height before it is normal again.
      if (placement.state !== "FULLSCREEN" && app.window.fits_content_height) this.noteChromeHeight(window.id, box);
      shown.push({
        page,
        box,
        stackIndex: index,
        isInteractive: !this.isGestureActive && !isViewing && (window.id === focused || !state.modes.isTouch),
      });
    });
    const covered = this.coveredWindowIds(drawn, new Set(shown.map(({ page }) => page.windowId)), focused);
    for (const { page, box, stackIndex, isInteractive } of shown) {
      this.show(page, box, stackIndex, isInteractive, covered.has(page.windowId));
      // A page is told again when its desktop, or whether that desktop is being viewed, changed since: a terminal
      // attaches to its session as a viewer or as a user by it.
      if (
        desktop !== null &&
        page.greetedDesktopId !== null &&
        (page.greetedDesktopId !== desktop.id || page.greetedIsViewing !== isViewing)
      ) {
        this.greet(page);
      }
    }
    for (const page of this.pages.values()) {
      if (!shownIds.has(page.windowId)) this.hide(page);
    }
    this.followIfRevised(windowsById);
    this.focusIfChanged(focused);
  }

  /** The overview (the multiplayer spec, section 8.2): every window of the active desktop the overview has a tile
   *  for, minimized ones included, has its page laid over the tile's content box at the tile's scale, inert; a
   *  pulled-out window's page stays in the chrome's own window, and every other page is hidden. Nothing holds the
   *  frame focus while the overview is up, so the focused window takes it back when the overview goes. */
  private reconcileOverview(
    overview: OverviewPresentation,
    windowsById: ReadonlyMap<string, { window: WindowRecord; desktop: Desktop }>,
  ): void {
    const state = this.store.getState();
    const desktop = activeDesktop(state);
    const placements = desktop === null ? [] : activePlacements(state);
    const shownIds = new Set<string>();
    for (const placement of placements) {
      const found = windowsById.get(placement.window_id);
      const scale = overview.scaleOf(placement.window_id);
      if (found === undefined || desktop === null || scale === null || scale <= 0) continue;
      if (placement.is_detached || placement.window_id === this.tornOutWindowId) continue;
      const app = appByName(state, found.window.app);
      if (app === undefined) continue;
      const page = this.pages.get(found.window.id) ?? this.create(found.window, app);
      shownIds.add(found.window.id);
      if (!this.prepareShownPage(page, app)) continue;
      const box = this.contentBox(found.window.id);
      if (box === null) {
        this.hide(page);
        continue;
      }
      this.showScaled(page, box, scale);
      if (page.greetedDesktopId !== null && page.greetedDesktopId !== desktop.id) this.greet(page);
    }
    for (const page of this.pages.values()) {
      if (!shownIds.has(page.windowId)) this.hide(page);
    }
    this.followIfRevised(windowsById);
    this.focusIfChanged(null);
  }

  /** Solo mode (the pull-out-window spec, section 7.5): the one window's page over the whole host, live, and no
   *  other page at all. It follows its window's path like any page. */
  private reconcileSolo(
    soloWindowId: string,
    windowsById: ReadonlyMap<string, { window: WindowRecord; desktop: Desktop }>,
  ): void {
    const state = this.store.getState();
    const found = windowsById.get(soloWindowId);
    const app = found === undefined ? undefined : appByName(state, found.window.app);
    for (const page of this.pages.values()) {
      if (page.windowId !== soloWindowId) this.hide(page);
    }
    if (found === undefined || app === undefined) return;
    const page = this.pages.get(soloWindowId) ?? this.create(found.window, app);
    if (!this.prepareShownPage(page, app)) return;
    const hostBox = this.host.getBoundingClientRect();
    this.show(page, { left: 0, top: 0, width: hostBox.width, height: hostBox.height }, 0, true, false);
    if (page.greetedDesktopId !== null && page.greetedDesktopId !== found.desktop.id) this.greet(page);
    this.followIfRevised(windowsById);
    this.focusIfChanged(soloWindowId);
  }

  /** The phone's policy: the shown window's page over the whole host, live and focused; the kept ones mounted and
   *  hidden; every other page destroyed. */
  private reconcileShown(
    shownId: string | null,
    alsoKeep: readonly string[],
    windowsById: ReadonlyMap<string, { window: WindowRecord; desktop: Desktop }>,
  ): void {
    const state = this.store.getState();
    const mounted = new Set([...alsoKeep, ...(shownId === null ? [] : [shownId])]);
    for (const page of [...this.pages.values()]) {
      if (!mounted.has(page.windowId)) this.destroy(page);
    }
    for (const windowId of mounted) {
      const found = windowsById.get(windowId);
      const app = found === undefined ? undefined : appByName(state, found.window.app);
      if (found === undefined || app === undefined) continue;
      const page = this.pages.get(windowId) ?? this.create(found.window, app);
      if (windowId !== shownId || !this.prepareShownPage(page, app)) {
        this.hide(page);
        continue;
      }
      const hostBox = this.host.getBoundingClientRect();
      this.show(page, { left: 0, top: 0, width: hostBox.width, height: hostBox.height }, 0, true, false);
      if (page.greetedDesktopId !== null && page.greetedDesktopId !== found.desktop.id) this.greet(page);
    }
    this.followIfRevised(windowsById);
    this.focusIfChanged(shownId !== null && this.pages.has(shownId) ? shownId : null);
  }

  /** Whether a page about to be shown can be: the page of an app that is stopped and that nothing brings back on
   *  a request is hidden and held (false), and a held page is reloaded once its app runs again. A stoppable app's
   *  page stays: the shell's parker answers it with a loading page until the app is up. */
  private prepareShownPage(page: LivePage, app: AppRecord): boolean {
    if (isAppShownStopped(this.store.getState(), app)) {
      page.isHeldForStop = true;
      this.hide(page);
      return false;
    }
    if (page.isHeldForStop) {
      page.isHeldForStop = false;
      this.reloadPage(page);
    }
    return true;
  }

  /** Follow the windows' paths only after the shell's own desktops update or layout load, never on a redraw or
   *  a local edit (an open, a close, a settings answer): between a page's own location report and the broadcast
   *  that stores it, the stored path is still the old one, and nothing must send the page back there. */
  private followIfRevised(windowsById: ReadonlyMap<string, { window: WindowRecord; desktop: Desktop }>): void {
    const desktopsRevision = this.store.getDesktopsRevision();
    const layoutLoadsRevision = this.store.getLayoutLoadsRevision();
    if (
      desktopsRevision === this.followedDesktopsRevision &&
      layoutLoadsRevision === this.followedLayoutLoadsRevision
    ) {
      return;
    }
    this.followedDesktopsRevision = desktopsRevision;
    this.followedLayoutLoadsRevision = layoutLoadsRevision;
    this.follow(windowsById);
  }

  /** The store changed: keep the window it focuses now, when the last reconcile focused another. */
  private notePassedFocus(): void {
    if (!this.isOnDesktop() || this.overview !== null) return;
    const focused = activeFocusedWindowId(this.store.getState());
    if (focused !== null && focused !== this.lastFocusedWindowId) this.passedFocusWindowIds.add(focused);
  }

  /** When the focused window changes, however it was raised, take the document's focus off every other window's
   *  page and give the focused window's page the frame focus once. A focus that went to another window and came
   *  back since the last reconcile is a change too. A change a show of the shell's own brought leaves the keyboard
   *  with whatever holds it (``leaveKeyboardWhileShowing``). */
  private focusIfChanged(focused: string | null): void {
    const isOwnShow = this.takeOwnShowArrival(focused);
    const hasPassedThroughAnother = this.passedFocusWindowIds.size > 0;
    this.passedFocusWindowIds.clear();
    if (focused === this.lastFocusedWindowId && !hasPassedThroughAnother) return;
    this.lastFocusedWindowId = focused;
    this.cancelFrameFocus();
    if (isOwnShow && this.isKeyboardHeldOutside(focused)) {
      this.keptKeyboardWindowId = this.activePage()?.windowId ?? null;
      return;
    }
    this.keptKeyboardWindowId = null;
    this.takeFocusFromOtherPages(focused);
    const page = focused === null ? undefined : this.pages.get(focused);
    if (page === undefined) return;
    this.cancelFrameFocus = requestFrameFocus(page.wrapper, {
      isStillWanted: () => this.isFocusHolder(page.windowId) && !this.isPressWaiting(),
      onPosted: () => {
        page.lastFocusPromptTick = this.watchedTicks;
      },
    });
    // However the window was raised: somebody put it on screen, and a page that binds no contract will say
    // nothing more about what happens in it. A page that has not loaded yet (the shell's boot, a window just
    // opened) may still declare the contract, so its raise says nothing; a click into it still counts.
    if (page.greetedDesktopId !== null) this.noteFocusLandingIn(page);
  }

  /** Whether the desktop's focused window is ``focused`` because of the show the shell is doing by itself: a layout
   *  arrived since the last reconcile and put in front a window of an app the show is for while the shell has yet to
   *  answer, or one of the windows it showed, which ends the show. Every reconcile takes it, so the layout loads
   *  revision it notes is the one the last reconcile saw. A change a gesture of this client's made comes with no
   *  layout. */
  private takeOwnShowArrival(focused: string | null): boolean {
    const layoutLoadsRevision = this.store.getLayoutLoadsRevision();
    const isLayoutLoaded = layoutLoadsRevision !== this.focusedLayoutLoadsRevision;
    this.focusedLayoutLoadsRevision = layoutLoadsRevision;
    const show = this.ownShow;
    if (show === null || !isLayoutLoaded || focused === null || !this.isOnDesktop() || this.overview !== null) {
      return false;
    }
    if (show.windowIds === null) {
      const app = findWindow(this.store.getState(), focused)?.window.app;
      return app !== undefined && show.apps.has(app);
    }
    if (!show.windowIds.has(focused)) return false;
    this.ownShow = null;
    return true;
  }

  /** Whether the keyboard is somewhere other than ``focused``'s page that a show of the shell's own leaves it: in
   *  another window's page, or in a field of the shell's own (the launcher's). */
  private isKeyboardHeldOutside(focused: string | null): boolean {
    const active = document.activeElement;
    if (active instanceof HTMLIFrameElement) {
      const page = this.pageOfFrame(active);
      return page !== undefined && page.windowId !== focused;
    }
    return active !== null && isEditableElement(active);
  }

  /** Whether ``windowId`` is the window the last reconcile focused and, on the desktop, still the one the store focuses. */
  private isFocusHolder(windowId: string): boolean {
    if (this.lastFocusedWindowId !== windowId) return false;
    return !this.isOnDesktop() || activeFocusedWindowId(this.store.getState()) === windowId;
  }

  /** Whether the pages lie over the desktop's windows, where the window the store focuses is the one the layer does. */
  private isOnDesktop(): boolean {
    return this.store.getSoloWindowId() === null && this.mountPolicy.kind === "all";
  }

  /** The window lost focus to a frame: when the frame is a contract-less page's and the shell did not prompt the
   *  focus, note the landing. */
  private noteFocusLandingInActiveFrame(): void {
    const page = this.activePage();
    if (page !== undefined && !this.isAnswerToPrompt(page)) this.noteReachLandingIn(page);
  }

  /** The page of an unfocused window the document's focus has landed in, where the layer acts on a landing. */
  private landedPage(): LivePage | undefined {
    const page = this.activePage();
    if (page === undefined || page.windowId === this.lastFocusedWindowId) return undefined;
    if (page.windowId === this.keptKeyboardWindowId) return undefined;
    // A window focused since the last reconcile may hold the focus from then, whatever the store focuses now.
    if (this.passedFocusWindowIds.has(page.windowId)) return undefined;
    if (!this.isShown(page) || page.isCovered || this.isGestureActive) return undefined;
    const state = this.store.getState();
    if (this.overview !== null || state.modes.isTouch || this.store.viewedDesktop() !== null) return undefined;
    // A raise leaves the focus in the old page until the next reconcile, so the layer's last focused window is skipped too.
    if (page.windowId === activeFocusedWindowId(state)) return undefined;
    return page;
  }

  /** Whether the landing in ``page`` is its answer to a message the shell posted it, and no press. */
  private isLandingAnAnswer(page: LivePage): boolean {
    return page === this.pageToHandBack || this.isAnswerToPrompt(page);
  }

  /** Whether a press holds the document's focus in an unfocused window's page the layer has yet to raise. */
  private isPressWaiting(): boolean {
    const page = this.landedPage();
    return page !== undefined && !this.isLandingAnAnswer(page);
  }

  /** Raise the unfocused window whose page frame holds the document's focus, unless the shell prompted that focus. */
  private raiseWindowOfActiveFrame(canHandBack: boolean): void {
    const page = this.landedPage();
    if (page === undefined) return;
    if (this.isLandingAnAnswer(page)) {
      // The focus cannot be handed back from inside the blur event; the next tick does.
      if (canHandBack) this.host.focus({ preventScroll: true });
      else this.pageToHandBack = page;
      return;
    }
    const isHeld =
      this.lastWatcherRaiseTick !== null && this.watchedTicks - this.lastWatcherRaiseTick < WATCHER_RAISE_HOLD_TICKS;
    if (isHeld) return;
    this.store.raiseWindow(page.windowId);
    const isRaised = activeFocusedWindowId(this.store.getState()) === page.windowId;
    // A raise the store refuses starts no hold.
    if (isRaised) this.lastWatcherRaiseTick = this.watchedTicks;
  }

  /** Whether a focus landing in the page now is its answer to a message the shell just posted it. */
  private isAnswerToPrompt(page: LivePage): boolean {
    return (
      page.lastFocusPromptTick !== null && this.watchedTicks - page.lastFocusPromptTick <= SHELL_PROMPT_SETTLE_TICKS
    );
  }

  /** Report focus landing in a page that binds no contract, at most once per throttle interval per page: the
   *  weak record of use for an app whose pages never report input (the app-usage-signals spec, section 6.4). */
  private noteFocusLandingIn(page: LivePage): void {
    if (page.hasCapabilities) return;
    const now = Date.now();
    if (now - page.lastFocusReportedAt < INPUT_REPORT_INTERVAL_MS) return;
    page.lastFocusReportedAt = now;
    notePageInput(page.windowId, page.app, "focus");
  }

  /** Report focus landing unprompted in a page that binds no contract, at most once per throttle interval per
   *  page: unlike a raise's, it says a person reached the window. */
  private noteReachLandingIn(page: LivePage): void {
    if (page.hasCapabilities) return;
    const now = Date.now();
    if (now - page.lastReachReportedAt < INPUT_REPORT_INTERVAL_MS) return;
    page.lastReachReportedAt = now;
    page.lastFocusReportedAt = now;
    noteReachedFocus(page.windowId, page.app);
  }

  private follow(windowsById: ReadonlyMap<string, { window: WindowRecord; desktop: Desktop }>): void {
    const state = this.store.getState();
    // A navigation this client asked for itself is meant even when it points the page back at a path the page
    // just reported leaving (the same draft handed over twice): the guard below is for stale snapshots, not this.
    const own = this.store.takeOwnNavigation();
    if (own !== null) {
      const page = this.pages.get(own.windowId);
      if (page !== undefined) page.pendingReport = null;
    }
    const reports = new Map<string, PageReport>();
    const windows: WindowRecord[] = [];
    for (const page of this.pages.values()) {
      const found = windowsById.get(page.windowId);
      if (found === undefined) continue;
      // A hidden page of an independent window on another desktop stays where it is until that desktop is
      // shown again, and nothing moves one while the active desktop's layout is still being read.
      if (found.window.scope === "independent" && !this.isOwnPathKnown(found, state)) continue;
      // The window as this client sees it: an independent window at this client's own stored path.
      const seen = effectiveWindow(state, found.window);
      // A stored record still naming the path a page reported leaving is a snapshot from before the shell
      // took the report (a broadcast from another cause meanwhile): it must not send the page back.
      if (page.pendingReport !== null) {
        if (seen.path === page.pendingReport.fromPath) continue;
        page.pendingReport = null;
      }
      windows.push(seen);
      reports.set(page.windowId, {
        lastReportedPath: page.lastReportedPath,
        isNavigationCapable: page.isNavigationCapable,
      });
    }
    for (const action of navigationsToFollow(windows, reports)) {
      const page = this.pages.get(action.windowId);
      const found = windowsById.get(action.windowId);
      if (page === undefined || found === undefined) continue;
      // Recorded at once, so a second broadcast before the page lands does not move it twice.
      page.lastReportedPath = action.path;
      if (action.mode === "navigate") {
        sendToChildFrame(page.frame, SHELL_NAVIGATE, { path: action.path });
      } else {
        const app = appByName(this.store.getState(), found.window.app);
        if (app !== undefined) this.pointPageAt(page, app, action.path);
      }
    }
  }

  /**
   * The shown pages the windows in front of them cover, both where the windows are drawn now and where they are
   * going: a window still travelling to its place covers nothing until it lands there, and one travelling away
   * uncovers at once. A window being moved or resized moves with no reconcile, so for the length of the gesture it
   * neither is covered nor covers: the pages behind the windows that stay put stay parked.
   * The focused window's page never is: nothing is in front of it, and parking it (its content dragged below the
   * backdrop) would take the keyboard from the window the user is in.
   */
  private coveredWindowIds(
    drawn: readonly DrawnWindow[],
    shownPageIds: ReadonlySet<string>,
    focused: string | null,
  ): Set<string> {
    const covered = new Set<string>();
    const gestureWindowId = this.store.windowGesture()?.windowId ?? null;
    const metrics = this.store.getMetrics();
    const backdrop = this.store.frameBackdrop();
    // While a fullscreen window is on screen the desktop paints over the taskbar's band as well.
    const drawnArea = this.store.isFullscreenShown() ? viewportRect(backdrop, metrics.taskbarHeight) : backdrop;
    // A shown page parked as covered still counts: whatever covers it covers the window's content area too.
    const isContentOpaque = drawn.map((entry) => entry.isPlaceholderShown || shownPageIds.has(entry.windowId));
    const going = drawn.map((entry, index) => ({
      rect: this.store.windowRect(entry.windowId),
      hasTitleBar: entry.hasTitleBar,
      isContentOpaque: isContentOpaque[index],
    }));
    const now = drawn.map((entry, index): FrontWindow | null => {
      const rect = this.windowBox(entry.windowId);
      return rect === null ? null : { rect, hasTitleBar: entry.hasTitleBar, isContentOpaque: isContentOpaque[index] };
    });
    const isStill = (index: number): boolean => drawn[index].windowId !== gestureWindowId;
    drawn.forEach((entry, index) => {
      const here = now[index];
      if (!shownPageIds.has(entry.windowId) || entry.windowId === focused || !isStill(index) || here === null) return;
      const goingFront = going.filter((_, frontIndex) => frontIndex > index && isStill(frontIndex));
      const isCoveredWhereGoing = isPageCovered(going[index], goingFront, drawnArea, metrics);
      const frontNow = now.filter(
        (front, frontIndex): front is FrontWindow => front !== null && frontIndex > index && isStill(frontIndex),
      );
      if (isCoveredWhereGoing && isPageCovered(here, frontNow, drawnArea, metrics)) covered.add(entry.windowId);
    });
    return covered;
  }

  /** Where a window's chrome is drawn right now (mid-travel included), in the host's pixels. */
  private windowBox(windowId: string): PixelRect | null {
    const box = this.measureInHost(`[${WINDOW_ID_ATTRIBUTE}="${CSS.escape(windowId)}"]`);
    return box === null ? null : { x: box.left, y: box.top, width: box.width, height: box.height };
  }

  private contentBox(windowId: string): HostRect | null {
    return this.measureInHost(`[${WINDOW_ID_ATTRIBUTE}="${CSS.escape(windowId)}"] [${WINDOW_CONTENT_ATTRIBUTE}]`);
  }

  /** The box of the element ``selector`` names under the backdrop, in the host's own pixels; null when it is absent
   *  or empty. The measurement is in screen pixels: while a viewed desktop is drawn in a letterbox (the multiplayer
   *  spec, section 8.3), the host and the chrome lie under one scale, and a page's position and size are in the
   *  host's unscaled pixels, so the box is divided by that scale. */
  private measureInHost(selector: string): HostRect | null {
    // Searched from the backdrop's root, not the host's parent: the overview's tiles lie outside the desktop's
    // stage the host sits in.
    const root = this.host.closest<HTMLElement>(`[${DESKTOP_ROOT_ATTRIBUTE}]`) ?? this.host.parentElement;
    const element = root?.querySelector<HTMLElement>(selector);
    if (element === undefined || element === null) return null;
    const box = element.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) return null;
    const origin = this.host.getBoundingClientRect();
    const scale = this.store.viewingLetterbox()?.scale ?? 1;
    return {
      left: (box.left - origin.left) / scale,
      top: (box.top - origin.top) / scale,
      width: box.width / scale,
      height: box.height / scale,
    };
  }

  private create(window: WindowRecord, app: AppRecord): LivePage {
    const wrapper = document.createElement("div");
    // A surface while the page loads, under the chrome (whose content box is transparent) and over the
    // wallpaper; the bottom corners follow the chrome's rounding. Clipped, not hidden: a hidden box is a scroll
    // container, which the page's own scrollIntoView would scroll.
    wrapper.className = `live-page absolute overflow-clip ${PAGE_CORNERS_CLASS} bg-surface`;
    const frame = document.createElement("iframe");
    frame.setAttribute(LIVE_PAGE_ATTRIBUTE, window.id);
    frame.setAttribute("sandbox", PAGE_FRAME_SANDBOX);
    frame.setAttribute("allow", pageFrameAllow(app));
    const state = this.store.getState();
    frame.title = effectiveWindowTitle(state, window, app);
    frame.className = "block h-full w-full border-0";
    wrapper.appendChild(frame);
    const openingPath = effectiveWindow(state, window).path;
    const page: LivePage = {
      windowId: window.id,
      app: window.app,
      wrapper,
      frame,
      isMicrophoneHandedOn: app.uses_microphone,
      lastReportedPath: openingPath,
      pendingReport: null,
      isNavigationCapable: false,
      isCloseChordCapable: false,
      hasCapabilities: false,
      lastFocusReportedAt: 0,
      lastReachReportedAt: 0,
      lastFocusPromptTick: null,
      greetedDesktopId: null,
      greetedIsViewing: false,
      isAgentWorking: false,
      isAvatarHeld: false,
      firstConversationStep: null,
      lastSentVisibility: null,
      isHeldForStop: false,
      isHidden: true,
      isCovered: false,
    };
    this.updateParking(page);
    // Every load, not just the first: a reload (a Refresh, or the page's own) is a fresh page that
    // has to be told who it is again, and has declared nothing yet.
    frame.addEventListener("load", () => {
      page.isNavigationCapable = false;
      page.isCloseChordCapable = false;
      page.hasCapabilities = false;
      page.lastSentVisibility = null;
      // Before the greeting, which a page answers by saying again what still holds.
      this.forgetPageReports(page);
      this.greet(page);
      this.syncVisibility(page, this.isShown(page));
    });
    this.pages.set(window.id, page);
    this.host.appendChild(wrapper);
    this.pointPageAt(page, app, openingPath);
    return page;
  }

  private destroy(page: LivePage): void {
    this.pages.delete(page.windowId);
    page.wrapper.remove();
    this.forgetPageReports(page);
  }

  private position(page: LivePage, box: HostRect): void {
    const style = page.wrapper.style;
    style.left = `${box.left}px`;
    style.top = `${box.top}px`;
    style.width = `${box.width}px`;
    style.height = `${box.height}px`;
  }

  /** Lay a page over an overview tile's box: at the size its window renders at (the box over the scale), scaled
   *  down from the box's top-left corner to fill it, inert, above the overview's scrim. */
  private showScaled(page: LivePage, box: HostRect, scale: number): void {
    this.markArrival(page, null);
    const style = page.wrapper.style;
    style.left = `${box.left}px`;
    style.top = `${box.top}px`;
    style.width = `${box.width / scale}px`;
    style.height = `${box.height / scale}px`;
    page.isHidden = false;
    page.isCovered = false;
    style.visibility = "";
    style.transformOrigin = "top left";
    style.transform = `scale(${scale})`;
    style.zIndex = OVERVIEW_PAGE_Z_INDEX;
    style.pointerEvents = "none";
    this.updateLayerPromotion(page);
    this.syncVisibility(page, true);
  }

  private show(page: LivePage, box: HostRect, stackIndex: number, isInteractive: boolean, isCovered: boolean): void {
    this.position(page, box);
    this.markArrival(page, this.options.windowArrivalOf(page.windowId));
    const style = page.wrapper.style;
    style.zIndex = windowPageZIndex(stackIndex);
    style.pointerEvents = isInteractive ? "auto" : "none";
    page.isHidden = false;
    page.isCovered = isCovered;
    this.updateParking(page);
    this.updateLayerPromotion(page);
    this.syncVisibility(page, true);
  }

  /** Mark the page's box as its window comes on screen (style.css), in the same pass as its chrome is drawn, so the
   *  two fade in together. */
  private markArrival(page: LivePage, arrival: WindowArrival | null): void {
    if (arrival === null) page.wrapper.removeAttribute(PAGE_ARRIVAL_ATTRIBUTE);
    else page.wrapper.setAttribute(PAGE_ARRIVAL_ATTRIBUTE, arrival);
  }

  private hide(page: LivePage): void {
    this.markArrival(page, null);
    page.isHidden = true;
    page.isCovered = false;
    this.updateParking(page);
    this.updateLayerPromotion(page);
    this.syncVisibility(page, false);
  }

  /** Give the page of the window being moved a compositor layer of its own for the length of the move, as its
   *  chrome has (``Window``): each move then slides the layer instead of repainting the page, and the repaints
   *  of a drag are what run the renderer out of GPU tile memory. */
  private updateLayerPromotion(page: LivePage): void {
    const isMoving = !page.isHidden && this.store.movingWindowId() === page.windowId;
    page.wrapper.style.willChange = isMoving ? "transform" : "";
  }

  /** Park a page that is hidden or covered, and take the document's focus out of it: a parked frame left holding
   *  it is the one the browser restores focus to when the chrome window's focus comes back, and the page would
   *  then report focus it never got from the user. */
  private updateParking(page: LivePage): void {
    const isParked = page.isHidden || page.isCovered;
    const style = page.wrapper.style;
    style.transform = isParked ? PARKED_TRANSFORM : "";
    style.visibility = isParked ? "hidden" : "";
    if (isParked && document.activeElement === page.frame) this.host.focus({ preventScroll: true });
  }

  private isShown(page: LivePage): boolean {
    return !page.isHidden;
  }

  /** The handshake names the desktop the page's window is on (a hidden page can reload while another desktop
   *  is active), falling back to the active one only for a window gone from every desktop. */
  private greet(page: LivePage): void {
    const state = this.store.getState();
    const found = findWindow(state, page.windowId);
    const desktopId = found?.desktop.id ?? state.activeDesktopId ?? "";
    const path = found === null ? "" : this.pathSeen(page, found, state);
    // Viewed means the window's desktop is the active one and not the viewer's own (the multiplayer spec, 8.3).
    const isViewing = desktopId === state.activeDesktopId && this.store.viewedDesktop() !== null;
    sendToChildFrame(page.frame, SHELL_HANDSHAKE, {
      clientId: state.clientId,
      windowId: page.windowId,
      desktopId,
      app: page.app,
      path,
      canReportBug: this.store.canReportBugFor(page.app),
      opensLocalFiles: this.store.getOpensLocalFiles(),
      opensWorkspaceSettings: this.store.getOpensWorkspaceSettings(),
      showsCoachMarks: this.store.getShowsCoachMarks(),
      declinesProviderRelay: this.store.getDeclinesProviderRelay(),
      // Only a page whose frame the shell hands the microphone may have it from the embedder.
      grantsMicrophoneOnRequest: page.isMicrophoneHandedOn && this.store.getGrantsMicrophoneOnRequest(),
      drawsContextMenus: this.store.getDrawsContextMenus(),
      isViewing,
      shellId: this.shellId,
    });
    page.greetedDesktopId = desktopId;
    page.greetedIsViewing = isViewing;
    sendToChildFrame(page.frame, SHELL_THEME, this.themeMessageFor(page, currentTheme(), isCurrentThemeRemembered()));
  }

  /** Tell every greeted page the theme the desktop now wears. */
  private sendTheme(theme: ThemeRef, isRemembered: boolean): void {
    for (const page of this.pages.values()) {
      if (page.greetedDesktopId !== null) {
        sendToChildFrame(page.frame, SHELL_THEME, this.themeMessageFor(page, theme, isRemembered));
      }
    }
  }

  /** Tell every greeted page somebody changed a keybinding; each re-fetches its own resolved chords. */
  broadcastKeybindingsChanged(): void {
    for (const page of this.pages.values()) {
      if (page.greetedDesktopId !== null) {
        sendToChildFrame(page.frame, SHELL_KEYBINDINGS_CHANGED, {});
      }
    }
  }

  private syncVisibility(page: LivePage, isVisible: boolean): void {
    // Nothing until the page has had its handshake: before its load there is nobody listening.
    if (page.greetedDesktopId === null || page.lastSentVisibility === isVisible) return;
    page.lastSentVisibility = isVisible;
    // A landing already waiting in the page is no answer to this message.
    if (isVisible && this.landedPage() !== page) page.lastFocusPromptTick = this.watchedTicks;
    sendToChildFrame(page.frame, isVisible ? SHELL_SHOWN : SHELL_HIDDEN);
  }

  /** The page whose frame holds the document's focus. */
  private activePage(): LivePage | undefined {
    const active = document.activeElement;
    return active instanceof HTMLIFrameElement ? this.pageOfFrame(active) : undefined;
  }

  /** ``shell:tour-target {target, box}`` from a page: where its control ``target`` is, or null for none. The frame has
   *  to be one the shell created; a target this shell does not know is dropped, and a box that is not one reads as
   *  none. */
  private takeTourTarget(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    const target = SHELL_TOUR_TARGETS.find((known) => known === payload.target);
    if (page === undefined || target === undefined) return;
    this.options.noteTourTarget(page.windowId, target, pageBoxOf(payload.box));
  }

  private pageOfFrame(frame: HTMLIFrameElement): LivePage | undefined {
    const windowId = frame.getAttribute(LIVE_PAGE_ATTRIBUTE);
    return windowId === null ? undefined : this.pages.get(windowId);
  }

  /** ``shell:capabilities`` from a page: what it can do, and the handshake again. The contract module is up
   *  before the frame's load (which waits for the page's own frames, a terminal's pty among them), so greeting it
   *  here tells a page whether it is viewed as soon as it can listen, and a viewed terminal attaches as a viewer
   *  from its first attach rather than after its load; the page takes a repeated handshake as it is. */
  private takeCapabilities(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    page.isNavigationCapable = payload.navigation === true;
    page.isCloseChordCapable = payload.closeChord === true;
    page.hasCapabilities = true;
    this.greet(page);
    // A page that loads the contract after its own load (a dynamic ``import()``) missed the visibility the load told
    // it. A page takes itself to be shown until told otherwise, so only a hidden one is told again.
    if (page.isHidden) {
      page.lastSentVisibility = false;
      sendToChildFrame(page.frame, SHELL_HIDDEN);
    }
  }

  private takeLocation(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    const path = payload.path;
    if (page === undefined || typeof path !== "string" || path === "") return;
    const title = typeof payload.title === "string" ? payload.title.trim().slice(0, MAX_WINDOW_TITLE_LENGTH) : "";
    // Remembered before the post, so this client's own report never navigates the page.
    page.lastReportedPath = path;
    const state = this.store.getState();
    const stored = findWindow(state, page.windowId);
    if (stored !== null) {
      const seenPath = effectiveWindow(state, stored.window).path;
      if (seenPath !== path) page.pendingReport = { fromPath: seenPath, path };
    }
    if (title !== "") page.frame.title = title;
    void this.store.reportLocation(page.windowId, path, title).then((isTaken) => {
      // A report the shell refused leaves the stored path in force, and the page follows it again.
      if (!isTaken && page.pendingReport?.path === path) page.pendingReport = null;
    });
  }

  /** ``shell:input`` from a page: a person pressed a key or the pointer in it; the heartbeat carries the window. */
  private takeInput(frame: HTMLIFrameElement): void {
    const page = this.pageOfFrame(frame);
    if (page !== undefined) notePageInput(page.windowId, page.app, "input");
  }

  /** ``shell:focused`` from a page: its window is raised. A page that is not shown (minimized, pulled out into the
   *  chrome's own window, or being pulled out) cannot have been chosen by the user, and a raise would bring its
   *  window back onto the desktop. A viewed page's focus raises nothing either (the multiplayer spec, section
   *  8.3): the stage is inert, so the focus is the page's own doing (a composer focused on load), nobody's
   *  gesture, and nothing to tell the user about. Nor does the report of a focus the page took in answer to a
   *  message the shell posted it while another window has become the focused one: the message was on its way as
   *  the user chose that window, and the watcher hands the keyboard back. */
  private takeFocused(frame: HTMLIFrameElement): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined || !this.isShown(page) || this.store.viewedDesktop() !== null) return;
    const isFocusedWindow = activeFocusedWindowId(this.store.getState()) === page.windowId;
    if (!isFocusedWindow && this.isAnswerToPrompt(page)) return;
    this.store.raiseWindow(page.windowId);
  }

  /** ``shell:start-with-text {text, requestId}`` from a page: the launcher's primary text action runs with it, on the
   *  active desktop (a page can only be pressed there), and the page is answered with
   *  ``shell:start-with-text-result``; the frame has to be one the shell created. */
  private takeStartWithText(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    this.startAndAnswer(
      frame,
      payload,
      SHELL_START_WITH_TEXT,
      SHELL_START_WITH_TEXT_RESULT,
      (text) => this.store.startWithText(text),
      (failure) => this.store.showStartFailure(failure),
      "redo",
    );
  }

  /** ``shell:ask-agent {text, requestId, delivery?}`` from a page ("Ask an agent to fix this"): the text is sent to
   *  the chat about the app of the page's window, shown beside that window (or where ``delivery`` says), and the page
   *  is answered with ``shell:ask-agent-result``. A refused ask is toasted with its own remedies
   *  (``showAskFailure``); a draft that could not be made is told as it is. */
  private takeAskAgent(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const windowId = this.pageOfFrame(frame)?.windowId ?? null;
    const delivery: AskDelivery =
      payload.delivery === "main-chat" || payload.delivery === "draft" ? payload.delivery : "app-chat";
    this.startAndAnswer(
      frame,
      payload,
      SHELL_ASK_AGENT,
      SHELL_ASK_AGENT_RESULT,
      (text) => this.store.askAgent(text, windowId, delivery),
      (failure, text) =>
        delivery === "draft"
          ? this.store.showStartFailure(failure)
          : this.store.showAskFailure(failure, text, windowId),
      "none",
    );
  }

  /** Run ``start`` with a page's text and answer the page with ``resultType`` once the window opened or the start
   *  failed; a start that throws is answered with the fallback, so the page's button never stays pending, worded for
   *  how it is asked again (``retry``: an ask's failure offers no second ask). A failure is the shell's to tell
   *  (``tell``): no page draws it. */
  private startAndAnswer(
    frame: HTMLIFrameElement,
    payload: Record<string, unknown>,
    type: string,
    resultType: string,
    start: (text: string) => Promise<StartOutcome>,
    tell: (failure: ShownFailure, text: string) => void,
    retry: RetryMeans,
  ): void {
    const text = this.textFromPage(frame, payload, type);
    if (text === null) return;
    const requestId = payload.requestId;
    if (typeof requestId !== "string" || requestId === "") {
      console.warn(`[si] ${type} ignored: it carried no request id (${JSON.stringify(payload)})`);
      return;
    }
    void start(text)
      .catch((error: unknown): StartOutcome => {
        console.error(`[si] ${type} failed`, error);
        return {
          isOpened: false,
          failure: {
            message: fallbackSentence(DEFAULT_WHAT_FAILED, { retry }),
            details: error instanceof Error ? error.message : String(error),
            isHelpOwed: true,
          },
        };
      })
      .then((outcome) => {
        sendToChildFrame(frame, resultType, { requestId, ...outcome });
        if (!outcome.isOpened) tell(outcome.failure, text);
      });
  }

  /** ``shell:draft-text {text}`` from a page (element-reference-menu plan section 5): the text is drafted into the
   *  chat the pinned draft launch path names; the frame has to be one the shell created. */
  private takeDraftText(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const text = this.textFromPage(frame, payload, SHELL_DRAFT_TEXT);
    if (text !== null) void this.store.draftText(text);
  }

  /** The text a page's text-carrying message holds: null when the frame is not one the shell created, or when
   *  the payload carries no string text (warned, with the message's type). */
  private textFromPage(frame: HTMLIFrameElement, payload: Record<string, unknown>, type: string): string | null {
    if (this.pageOfFrame(frame) === undefined) return null;
    const text = payload.text;
    if (typeof text !== "string") {
      console.warn(`[si] ${type} ignored: it carried no text (${JSON.stringify(payload)})`);
      return null;
    }
    return text;
  }

  /** ``shell:message {message}`` from a page: a message of the page's own (a ``type`` and its fields, such as
   *  ``open:file``), delivered to the apps registered for its type, with the page's app as its sender. The frame has
   *  to be one the shell created. */
  private takeMessage(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    const message = payload.message;
    if (message === null || typeof message !== "object" || typeof (message as { type?: unknown }).type !== "string") {
      console.warn(`[si] shell:message ignored: it carried no message with a type (${JSON.stringify(payload)})`);
      return;
    }
    void this.store.relayEmbedderMessage(message as EmbedderMessage, page.app);
  }

  /** ``shell:open-link {url}`` from a page: a link that is not the page's own (a local URL, a ``file:`` URL, another
   *  app's address or another workspace's, an external web, ``mailto:`` or ``tel:`` link), which the shell opens where
   *  ``openLink`` says, or refuses with a notice. The frame has to be one the shell created. */
  private takeOpenLink(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    const url = payload.url;
    if (typeof url !== "string" || url === "") {
      console.warn(`[si] shell:open-link ignored: it carried no url (${JSON.stringify(payload)})`);
      return;
    }
    void this.store.openLink(url, window.location.host, page.app);
  }

  /** ``shell:report-bug {message, details}`` from a page: the bug report about that failure opens, where the
   *  embedder opens one and the page's app is built in (a user's own app's handshake says ``canReportBug: false``,
   *  and its report is dropped here too); the frame has to be one the shell created. A payload that holds no failure
   *  (an older page, a malformed one) still opens the report, with nothing attached. */
  private takeReportBug(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    const failure = reportedFailureOf(payload);
    if (failure === null) console.warn(`[si] shell:report-bug carried no failure (${JSON.stringify(payload)})`);
    this.store.reportBugFromPage(page.app, failure);
  }

  /** ``shell:show-coach-card {text, chromeAnchor}`` or ``{text, target}`` from a page: the page's words as a
   *  one-button card under a control of the Imbue Studio chrome, or said by the agent's avatar. The frame
   *  has to be one the shell created; a text that is empty or too long, or a payload that does not name exactly
   *  one place this shell knows, is dropped without a word, since the page that sent it may be newer than this
   *  shell. */
  private takeShowCoachCard(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    if (this.pageOfFrame(frame) === undefined) return;
    const text = payload.text;
    if (typeof text !== "string" || text === "" || text.length > MAX_COACH_CARD_TEXT_LENGTH) return;
    const place = coachCardPlaceOf(payload);
    if (place === null) return;
    this.options.showCoachCard(text, place);
  }

  /** ``shell:agent-working {isWorking}`` from a page: whether an agent is working in what the page shows, kept as
   *  the page's last word until it loads again or goes away. The frame has to be one the shell created; a message
   *  that carries no boolean is dropped without a word, since the page that sent it may be newer than this shell. */
  private takeAgentWorking(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    const isWorking = payload.isWorking;
    if (page === undefined || typeof isWorking !== "boolean" || page.isAgentWorking === isWorking) return;
    page.isAgentWorking = isWorking;
    this.tellPagesAgentWorking();
  }

  /** Drop what a page said of an agent working: the page that said it is gone, or is a fresh page now. */
  private forgetAgentWorking(page: LivePage): void {
    if (!page.isAgentWorking) return;
    page.isAgentWorking = false;
    this.tellPagesAgentWorking();
  }

  private tellPagesAgentWorking(): void {
    this.options.notePagesAgentWorking([...this.pages.values()].some((page) => page.isAgentWorking));
  }

  /** ``shell:avatar-hold {isHeld}`` from a page: whether it holds the avatar out of sight, drawing the agent's
   *  character itself, kept as the page's last word until it loads again or goes away, so a page that is gone never
   *  keeps the avatar hidden. The frame has to be one the shell created; a message that carries no boolean is dropped
   *  without a word, since the page that sent it may be newer than this shell. */
  private takeAvatarHold(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    const isHeld = payload.isHeld;
    if (page === undefined || typeof isHeld !== "boolean" || page.isAvatarHeld === isHeld) return;
    page.isAvatarHeld = isHeld;
    this.tellPagesAvatarHeld();
  }

  private forgetAvatarHold(page: LivePage): void {
    if (!page.isAvatarHeld) return;
    page.isAvatarHeld = false;
    this.tellPagesAvatarHeld();
  }

  private tellPagesAvatarHeld(): void {
    this.options.notePagesAvatarHeld([...this.pages.values()].some((page) => page.isAvatarHeld));
  }

  /** ``shell:avatar-flight {box}`` from a page: the character it draws in that box of its viewport
   *  flies into the avatar, put in the shell's viewport by where the page's frame is drawn. The page is told whether
   *  the flight was taken: no for a page that is not shown or that a window in front covers, a box that is not one,
   *  and a flight ``flyAvatar`` does not take. The frame has to be one the shell created. */
  private takeAvatarFlight(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    const box = pageBoxOf(payload.box);
    const isTaken =
      box !== null &&
      this.isShown(page) &&
      !page.isCovered &&
      this.options.flyAvatar(boxInFramingViewport(box, frame));
    sendToChildFrame(frame, SHELL_AVATAR_FLIGHT_TAKEN, { isTaken });
  }

  /** ``shell:first-conversation-step {isPending, isTourAsked}`` from a page: whether the workspace's first
   *  conversation is still following its script, and whether it ended asking to see what Studio can do, kept as the
   *  page's last word until it loads again or goes away, so a page that is gone never holds the checklist or the
   *  tour back. A page's first word since its load is passed on whatever it says, since the tour waits to hear one;
   *  the same word again is not. The frame has to be one the shell created; a message whose ``isPending`` is not a
   *  boolean is dropped, and one with no ``isTourAsked`` (an older page) says the tour was not asked for. */
  private takeFirstConversationStep(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    const isPending = payload.isPending;
    if (page === undefined || typeof isPending !== "boolean") return;
    const isTourAsked = payload.isTourAsked === true;
    const said = page.firstConversationStep;
    if (said !== null && said.isPending === isPending && said.isTourAsked === isTourAsked) return;
    page.firstConversationStep = { isPending, isTourAsked };
    this.tellPagesFirstConversationPending(true);
  }

  private forgetFirstConversationStep(page: LivePage): void {
    const said = page.firstConversationStep;
    page.firstConversationStep = null;
    if (said === null || (!said.isPending && !said.isTourAsked)) return;
    this.tellPagesFirstConversationPending(false);
  }

  private tellPagesFirstConversationPending(isSaidByPage: boolean): void {
    const steps = [...this.pages.values()].map((page) => page.firstConversationStep);
    this.options.notePagesFirstConversationPending(
      steps.some((step) => step?.isPending === true),
      isSaidByPage,
      steps.some((step) => step?.isTourAsked === true),
    );
  }

  /** ``shell:start-tour`` from a page: the show-around tour starts from its first card. The frame has to be one the
   *  shell created. */
  private takeStartTour(frame: HTMLIFrameElement): void {
    if (this.pageOfFrame(frame) === undefined) return;
    this.options.startTour();
  }

  /** ``shell:onboarding-activity`` from a page: a click on the onboarding checklist or a use of Getting Started,
   *  reported for the shell's activity log with the page's app as the shell knows it. The frame has to be one the
   *  shell created; a payload that is no report this build knows is dropped without a word, since the page that
   *  sent it may be newer than this shell. */
  private takeOnboardingActivity(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    const activity = pageActivityOf(payload, page.app);
    if (activity !== null) this.store.reportOnboardingActivity(activity);
  }

  private noteChromeHeight(windowId: string, contentBox: HostRect): void {
    const windowBox = this.windowBox(windowId);
    if (windowBox === null) return;
    this.store.noteWindowChromeHeight(windowId, Math.round(windowBox.height - contentBox.height));
  }

  /** ``shell:content-height {height, width}`` from a page: how tall its content is, in pixels, at the width it
   *  measured it at. The frame has to be one the shell created. */
  private takeContentHeight(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    const { height, width } = payload;
    if (page === undefined || !isPositiveNumber(height) || !isPositiveNumber(width)) return;
    this.store.noteContentHeight(page.windowId, Math.ceil(height), width);
  }

  /** Drop what a page said that the shell keeps as its last word: the page that said it is gone, or is a fresh page
   *  now. */
  private forgetPageReports(page: LivePage): void {
    this.forgetAgentWorking(page);
    this.forgetAvatarHold(page);
    this.forgetFirstConversationStep(page);
  }

  private takeOpen(frame: HTMLIFrameElement, payload: Record<string, unknown>): void {
    const page = this.pageOfFrame(frame);
    if (page === undefined) return;
    const path = payload.path;
    if (typeof path !== "string") {
      console.warn(`[si] shell:open ignored: it carried no path (${JSON.stringify(payload)})`);
      return;
    }
    const ifPresent = payload.ifPresent === "new" ? "new" : "focus";
    void this.store.openPathFromWindow(page.windowId, path, ifPresent);
  }
}
