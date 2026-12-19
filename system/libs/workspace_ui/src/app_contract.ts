/**
 * The browser-side app contract (workspace app model, contracts.md section 10, extended for
 * the desktop interface by docs/system/blueprint/desktop-interface/contracts.md section 7):
 * the one postMessage module an app page imports to speak to the workspace shell that frames
 * it.
 *
 * Built as its own library entry (`vite.contract.config.ts`) into the shell's static output,
 * and served by every app at `/_static/app_contract.js` from its own origin: a page imports it
 * as a module, and a module import is a fetch without cookies, which the desktop client's
 * forwarder and the share gateway refuse across origins (the shell serves it too, with a
 * permissive CORS header, for the e2e stub pages). The chat document, which lives in this
 * same source tree, imports the source directly. The served file has no other dependencies: this
 * module imports only the icon set, which imports nothing and which the library build bundles in.
 *
 * Trust: a page accepts a message only from `window.parent` (a nested third-party frame can
 * post here but can never satisfy that identity), and sends only to `window.parent`. The
 * target origin is `*` for the reason the Imbue Studio embed contract gives: the workspace's own
 * `frame-ancestors` policy means only a workspace-family document can frame this page at all.
 * Unknown types are ignored and shipped types never change meaning; the contract evolves by
 * adding types.
 *
 * A page knows a shell frames it once a handshake arrives from its parent (``hasShell``); a page
 * framed by anything else, such as the chat root opened on its own, has no shell to ask, so its
 * links and popups stay the browser's.
 *
 * Once a shell frames a page, its link clicks follow one rule, so no app carries link code of its own
 * (``followLinkClick``): a link to the page's own origin navigates the page, or opens a window
 * of its app for a new-window click; any other link (a local URL, another app's address, a
 * ``file:`` URL, an external web, ``mailto:``, ``tel:`` or custom-scheme link) goes to the shell,
 * which opens it where it belongs: an external one in the app registered for it, else outside the
 * workspace.
 *
 * Its script popups (``window.open``) follow the same rule for what the workspace
 * opens itself (``popupHandedOn``): a page of its own app opens a window of the app, and a local
 * URL, another app's address (on the page's own share domain too) or a ``file:`` URL goes to the
 * shell; the call answers null, as a blocked popup does. A popup to any other site, a blank window,
 * and other schemes stay the browser's, since a script that opened one may need the window back.
 * A call that names a frame of the page stays the browser's, and one that names ``_self`` follows
 * the rule for a plain click: the page's own origin navigates the page, any other link goes to the
 * shell.
 *
 * Its microphone requests (``navigator.mediaDevices.getUserMedia``) ask the chrome for a microphone the frame refuses.
 * Imbue Studio in a browser frames a workspace without the microphone until the user allows it there, and asks the
 * user when a page asks it for the microphone (``minds:request-microphone``, embed contract v24): on Allow it loads
 * the workspace again with the microphone. So a request the frame refuses sends that message, and still fails as the
 * browser failed it: to the shell, which passes it up to the chrome unchanged, when the shell's handshake says the
 * chrome grants the microphone on request (``grantsMicrophoneOnRequest``, said only to a page whose frame the shell
 * hands the microphone), and to a parent that greeted the page with no handshake, which may be the chrome itself
 * framing an app directly (the chrome takes the request only for a frame it held the microphone back from). It is
 * the one embed contract message sent from here, since the served file bundles no embed module, so that every app
 * page asks without code of its own.
 */

import { icon } from "./components/icons";

/** Shell to app: sent after every `load` of the frame; says which window, desktop, path, and client this page is in,
 *  and whether "Report a bug" can work here (the embedder opens a bug report and the page's app is built in). */
export const SHELL_HANDSHAKE = "shell:handshake";
/** App to chrome, passed up unchanged by the shell (embed contract v24 ``REQUEST_MICROPHONE``): the page asked for a
 *  microphone its frame was not given. No payload. */
const REQUEST_MICROPHONE = "minds:request-microphone";
/** Shell to app: the window became visible in this client. */
export const SHELL_SHOWN = "shell:shown";
/** Shell to app: the window stopped being visible in this client. */
export const SHELL_HIDDEN = "shell:hidden";
/** Shell to app: the close chord fired while this window was focused. */
export const SHELL_CLOSE_REQUEST = "shell:close-request";
/** Shell to app: the theme the shell wears, the desktop on screen's (or one the theme chooser is previewing), its
 *  revision, and whether it is such a preview (docs/system/blueprint/workspace-themes/, section 5.3), sent after the
 *  handshake and on every change; the page wears it, and remembers it unless it is a preview
 *  (`themes/themeClient.ts`). */
export const SHELL_THEME = "shell:theme";
/** Shell to app: somebody changed a keybinding; the page re-fetches its own backend's
 *  `/api/keybindings/me` (no payload: each app resolves for its own actions and identity). */
export const SHELL_KEYBINDINGS_CHANGED = "shell:keybindings-changed";
/** Shell to app: the window's path changed elsewhere; the page should show that path in place. */
export const SHELL_NAVIGATE = "shell:navigate";
/** Shell to app: files for the page to take as attachments of what it is composing (a picture picked in the shell for
 *  a request the shell drafted into the page). `id` names the hand-over: a page that takes the files answers
 *  `shell:files-attached` with it, and the shell sends the hand-over again until it hears that. */
export const SHELL_ATTACH_FILES = "shell:attach-files";
/** App to shell: the page took the files of the hand-over `id`. */
export const SHELL_FILES_ATTACHED = "shell:files-attached";
/** Shell to app: the shell raised this page's window and asks it to take the keyboard (posted by `terminalFocus.ts`). */
export const FRAME_FOCUS_REQUEST = "ttyd-focus";
/** App to shell: what this page can do, sent once on connect. */
export const SHELL_CAPABILITIES = "shell:capabilities";
/** App to shell: the page received focus; the shell raises its window. */
export const SHELL_FOCUSED = "shell:focused";
/** App to shell: a person touched the page (a pointer press or a key), throttled. The shell's presence heartbeat
 *  reads activity off it, since input inside an app's frame never bubbles to the shell's own window. */
export const SHELL_INPUT = "shell:input";
/** App to shell: the page reports where it is and what it is called. */
export const SHELL_LOCATION = "shell:location";
/** App to shell: open another page of this app beside this one. */
export const SHELL_OPEN = "shell:open";
/** App to shell: start something with a text (``{text, requestId}``; launcher-and-getting-started plan section 3.7):
 *  the shell runs its launcher's primary text action with it, so a page never names the app that takes it, and
 *  answers with ``shell:start-with-text-result``. */
export const SHELL_START_WITH_TEXT = "shell:start-with-text";
/** Shell to app: how a page's ``shell:start-with-text`` went, in ``shell:ask-agent-result``'s shape. */
export const SHELL_START_WITH_TEXT_RESULT = "shell:start-with-text-result";
/** App to shell: ask an agent something about the app this page belongs to (``{text, requestId, delivery?}``): the
 *  shell puts the assist command and the app and window the ask came from in front of the text (``assistRequest``)
 *  and sends it to the chat about the page's app, shown beside the page's window, through the launch path that
 *  declares where an ask's text goes, so a page never names the app that takes it; with no such launch path, from a
 *  page of an internal app, or for the ``main-chat`` delivery, it runs its launcher's primary text action instead.
 *  The ``draft`` delivery leaves the same message unsent in a chat's message box. It answers with
 *  ``shell:ask-agent-result``. */
export const SHELL_ASK_AGENT = "shell:ask-agent";
/** Shell to app: how a page's ``shell:ask-agent`` went (``{requestId, isOpened: true}``, or
 *  ``{requestId, isOpened: false, failure: {message, details, isHelpOwed}}``), once the chat's window is on the
 *  desktop or the launch failed. */
export const SHELL_ASK_AGENT_RESULT = "shell:ask-agent-result";
/** App to shell: draft a text into a chat, unsent (element-reference-menu plan section 5): the shell runs the
 *  pinned app's draft launch path with it, as its own "Design your own..." does, so a page never names the app. */
export const SHELL_DRAFT_TEXT = "shell:draft-text";
/** App to shell: a message for whichever apps registered its type (``open:file``, ...; desktop-interface
 *  contracts.md section 5.6), so a page says what it wants done without naming the app that does it. */
export const SHELL_MESSAGE = "shell:message";
/** App to shell: open a link that is not the page's own -- a local URL, one of the workspace's app addresses (another
 *  app's page) or another workspace's, a ``file:`` URL, an external web, ``mailto:``, ``tel:`` or custom-scheme link
 *  -- which only the shell can put where it belongs: it opens the app's window there (for a local URL, the app on whose
 *  ``<label>.localhost`` host or registered port it is, else the workspace's browser), the file in Files, an
 *  external link in the app registered for it or else outside the workspace, or says why it cannot. */
export const SHELL_OPEN_LINK = "shell:open-link";
/** App to shell: open Imbue Studio's bug report about a failure (``{message, details}``, a ``ReportedFailure``), as
 *  the shell's own "Report a bug" does. The shell acts on it only where its handshake said ``canReportBug``, since
 *  only the shell can reach the embedder that opens one. */
export const SHELL_REPORT_BUG = "shell:report-bug";

/** App to shell: whether the first run's provider page is still owed (the chat app's word for it); while it is, the
 *  shell covers the desktop with that page, and takes the cover down when it stops being owed. */
export const SHELL_FIRST_RUN_PROVIDER_STEP = "shell:first-run-provider-step";

/** App to shell: whether the workspace's first conversation is still following its script, and whether it ended
 *  asking to see what Studio can do (the chat app's word for both), sent once the page knows and when either
 *  changes. The shell keeps each page's last report and drops it when the page goes away or loads again, so a page
 *  that is greeted says it again; while any page says the conversation is under way, the shell shows nothing by
 *  itself on the agent's work (neither the onboarding checklist nor its show-around tour), and once it is over, a
 *  conversation that asked to see what Studio can do has the shell run its tour where it would otherwise put the
 *  checklist on screen. Only a conversation an older build ended on its welcome's "See what Studio can do" asks it:
 *  no pick of today's welcome does. */
export const SHELL_FIRST_CONVERSATION_STEP = "shell:first-conversation-step";

/** App to shell: run the show-around tour from its first card, whether or not it has run before, as the launcher's
 *  "Show me around" does. */
export const SHELL_START_TOUR = "shell:start-tour";

/** App to shell: something a person did with an onboarding surface (``ShellOnboardingActivity``), which the shell
 *  writes to its client-activity log. It carries members of fixed sets and short identifiers only, never text a
 *  person typed or a prompt; the shell drops a report that holds anything else. */
export const SHELL_ONBOARDING_ACTIVITY = "shell:onboarding-activity";

/** App to shell: the height in CSS pixels the page's content needs and the width it measured that height at
 *  (``{height, width}``), sent by ``reportContentHeight`` once greeted and whenever either changes. The shell draws
 *  the window that tall, its chrome added, when the app's manifest declares ``fits_content_height``, and ignores the
 *  report for any other window. The width tells the content changing (a new height at the same width) from the same
 *  content rewrapped (a new height at a new width): only the first undoes a height a person set. */
export const SHELL_CONTENT_HEIGHT = "shell:content-height";

/** App to shell: show a one-button card with the page's words in one place (``ShellCoachCardPlace``): under a
 *  control of the Imbue Studio chrome, which is ringed while the card is up, or said by the agent's avatar,
 *  whose window the shell brings forward. The shell shows it while its tour shows nothing, in place of a coach card
 *  that is up, and in place of its tour's last card; during any other tour card the request is dropped. It also
 *  drops a text that is empty or
 *  longer than ``MAX_COACH_CARD_TEXT_LENGTH`` and a place it does not know. */
export const SHELL_SHOW_COACH_CARD = "shell:show-coach-card";

/** App to shell: whether an agent is working in what the page shows (a reply under way in a chat), sent when that
 *  changes. The shell keeps each page's last report and drops it when the page goes away or loads again, so a page
 *  that is greeted while it has said yes says so again. */
export const SHELL_AGENT_WORKING = "shell:agent-working";

/** App to shell: whether the page holds the workspace's avatar out of sight (``{isHeld}``), because it draws the
 *  agent's character itself (the chat's first-run welcome) and two must never show at once. The shell keeps each
 *  page's last report and drops it when the page goes away or loads again, so a page that is greeted while it holds the
 *  avatar says so again; while any page holds it, the avatar floating over the desktop is laid out but unseen. */
export const SHELL_AVATAR_HOLD = "shell:avatar-hold";

/** App to shell: ``{box}``, fly the agent's character the page draws in ``box`` (a ``PageBox``: the resting body's
 *  box in the page's viewport) into the workspace's avatar. The shell answers ``shell:avatar-flight-taken``. A shell
 *  that takes the flight draws the character in the box before it answers, flies it into the avatar floating over
 *  the desktop over ``AVATAR_FLIGHT_MS``, and keeps the avatar out of sight until it lands there; a shell with no such
 *  avatar, or that cannot see the box, answers no. A relay that forwards the message (the chat root) puts the box in
 *  its own viewport first (``boxInFramingViewport``). */
export const SHELL_AVATAR_FLIGHT = "shell:avatar-flight";

/** Shell to app: whether the shell took the page's ``shell:avatar-flight`` (``{isTaken}``). Yes: the shell draws the
 *  character now, so the page stops drawing its own. No: the character stays the page's to draw. */
export const SHELL_AVATAR_FLIGHT_TAKEN = "shell:avatar-flight-taken";

/** How long the shell's flight of the agent's character into the avatar takes, from its answer to the landing. */
export const AVATAR_FLIGHT_MS = 950;

/** Shell to app: ``{target}``, where the page's control marked ``data-tour-target="<target>"`` (one of
 *  ``SHELL_TOUR_TARGETS``) is, so a tour card can point at it. ``connectToShell`` answers it for every page with
 *  ``shell:tour-target``; a page that marks no such control answers with no box. */
export const SHELL_LOCATE_TOUR_TARGET = "shell:locate-tour-target";

/** App to shell: ``{target, box}``, the answer to ``shell:locate-tour-target``: the marked control's box in the page's
 *  viewport, in CSS pixels (``{left, top, width, height}``), or null when the page shows none. */
export const SHELL_TOUR_TARGET = "shell:tour-target";

/** The attribute a page marks a control the shell's tour points at with, and the controls a tour card can name. */
export const TOUR_TARGET_ATTRIBUTE = "data-tour-target";
export const SHELL_TOUR_TARGETS = ["model-picker", "composer-plus"] as const;
export type ShellTourTarget = (typeof SHELL_TOUR_TARGETS)[number];

/** The attribute that marks a page's control as tour ``target``, to spread into the control's attributes. */
export function tourTargetAttrs(target: ShellTourTarget): { readonly [TOUR_TARGET_ATTRIBUTE]: ShellTourTarget } {
  return { [TOUR_TARGET_ATTRIBUTE]: target };
}

/** A box in a page's viewport, in CSS pixels, as ``shell:tour-target`` and ``shell:avatar-flight`` carry it. */
export interface PageBox {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

/** ``box``, in the viewport of the page ``frame`` shows, put in the viewport of the document ``frame`` is in: offset by
 *  where the frame is drawn and its border, and scaled as the frame is drawn (an overview tile draws a page smaller
 *  than it lays it out). */
export function boxInFramingViewport(box: PageBox, frame: HTMLIFrameElement): PageBox {
  const drawn = frame.getBoundingClientRect();
  const scaleX = frame.offsetWidth > 0 ? drawn.width / frame.offsetWidth : 1;
  const scaleY = frame.offsetHeight > 0 ? drawn.height / frame.offsetHeight : 1;
  return {
    left: drawn.left + (frame.clientLeft + box.left) * scaleX,
    top: drawn.top + (frame.clientTop + box.top) * scaleY,
    width: box.width * scaleX,
    height: box.height * scaleY,
  };
}

/** The box, in ``doc``'s viewport, of the first of its controls marked as tour ``target`` that is laid out, or null
 *  when none is. A page can hold its controls in frames of its own origin (the chat's list frames each chat it
 *  shows), so the frames it lays out are searched too, after its own controls; a frame of another origin is not
 *  readable, and is passed over. */
export function tourTargetBox(doc: Document, target: ShellTourTarget): PageBox | null {
  for (const element of doc.querySelectorAll(`[${TOUR_TARGET_ATTRIBUTE}="${target}"]`)) {
    const rect = element.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
    }
  }
  for (const frame of doc.querySelectorAll("iframe")) {
    const frameRect = frame.getBoundingClientRect();
    const inner = frame.contentDocument;
    if (frameRect.width === 0 || frameRect.height === 0 || inner === null) continue;
    const box = tourTargetBox(inner, target);
    if (box !== null) return boxInFramingViewport(box, frame);
  }
  return null;
}

/** The box a ``shell:tour-target`` payload carries (or the embedder's ``minds:chrome-anchor-box``), or null when it
 *  carries none or one that is not a box. */
export function pageBoxOf(value: unknown): PageBox | null {
  if (value === null || typeof value !== "object") return null;
  const { left, top, width, height } = value as Record<string, unknown>;
  const isFiniteNumber = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n);
  if (!isFiniteNumber(left) || !isFiniteNumber(top) || !isFiniteNumber(width) || !isFiniteNumber(height)) return null;
  return width > 0 && height > 0 ? { left, top, width, height } : null;
}

/** The controls of the Imbue Studio chrome a coach card can sit under, as the embed contract names them
 *  (``minds:highlight-chrome``). */
export const SHELL_CHROME_ANCHORS = ["workspace-switcher", "permissions", "settings", "share", "help"] as const;
export type ShellChromeAnchor = (typeof SHELL_CHROME_ANCHORS)[number];

/** What the shell draws that can say a coach card: the agent's avatar. */
export const SHELL_COACH_CARD_TARGETS = ["avatar"] as const;
export type ShellCoachCardTarget = (typeof SHELL_COACH_CARD_TARGETS)[number];

/** Where a coach card goes: under a control of the chrome (``chromeAnchor``), or at something the shell draws
 *  (``target``). A message names exactly one. */
export type ShellCoachCardPlace =
  { readonly chromeAnchor: ShellChromeAnchor } | { readonly target: ShellCoachCardTarget };

/** The place a ``shell:show-coach-card`` payload names, or null when it names none, both, or one this build does
 *  not know. */
export function coachCardPlaceOf(payload: Readonly<Record<string, unknown>>): ShellCoachCardPlace | null {
  const { chromeAnchor, target } = payload;
  if ((chromeAnchor === undefined) === (target === undefined)) return null;
  if (chromeAnchor !== undefined) {
    const anchor = SHELL_CHROME_ANCHORS.find((known) => known === chromeAnchor);
    return anchor === undefined ? null : { chromeAnchor: anchor };
  }
  const known = SHELL_COACH_CARD_TARGETS.find((candidate) => candidate === target);
  return known === undefined ? null : { target: known };
}

/** The longest text a coach card carries. */
export const MAX_COACH_CARD_TEXT_LENGTH = 500;

/** The bare host names of this machine (a ``*.localhost`` host is local too). */
export const LOCAL_HOSTNAMES: ReadonlySet<string> = new Set(["localhost", "127.0.0.1", "[::1]"]);

/** Whether ``url`` leaves this machine (a ``mailto:`` or ``tel:`` link included): exactly the rule Imbue Studio's
 *  ``isExternalUrl`` applies to a popup (``link-externality-vectors.json`` keeps the two in step). */
export function isExternalUrl(url: URL): boolean {
  if (url.protocol === "mailto:" || url.protocol === "tel:") return true;
  if (url.protocol !== "http:" && url.protocol !== "https:") return false;
  const host = url.hostname.toLowerCase();
  return !LOCAL_HOSTNAMES.has(host) && !host.endsWith(".localhost");
}

/** Schemes a browser loads, or refuses, itself. */
const IN_BROWSER_SCHEMES: ReadonlySet<string> = new Set([
  "http:",
  "https:",
  "ws:",
  "wss:",
  "file:",
  "data:",
  "blob:",
  "about:",
  "javascript:",
  "filesystem:",
  "chrome:",
  "chrome-untrusted:",
  "chrome-extension:",
  "devtools:",
  "view-source:",
]);

/** Whether ``url`` is a custom-scheme link (``slack:``, ``vscode:``), which the app it belongs to opens unless an app
 *  of the workspace takes it: exactly Imbue Studio's ``isCustomSchemeUrl`` (``link-externality-vectors.json`` keeps
 *  the two in step). */
export function isCustomSchemeUrl(url: URL): boolean {
  return !IN_BROWSER_SCHEMES.has(url.protocol) && url.protocol !== "mailto:" && url.protocol !== "tel:";
}

/** A label that starts a workspace coordinate: ``host-<hex>`` (``agent-`` is
 *  the legacy spelling of the same coordinate), or a bare 32-hex label -- the
 *  share label leading a workspace-keyed share domain
 *  (``<share-label>.<user-hash>.<region>.<domain>``). App labels can never
 *  match either form: ``host-``/``agent-`` prefixes are reserved in
 *  forward_port.py, and a minted label is always ``<name>-<rand>`` (the hyphen
 *  plus non-hex name keeps it out of the bare 32-hex shape). */
const WORKSPACE_COORDINATE_LABEL = /^(?:(?:host|agent)-[a-f0-9]+|[a-f0-9]{32})$/i;

/** The workspace coordinate within ``host``: the first coordinate label and
 *  everything after it (``host-<hex>.localhost:8421`` locally,
 *  ``host-<hex>.<user>.<region>.<domain>`` on a legacy share,
 *  ``<share-label>.<user-hash>.<region>.<domain>`` on a workspace-keyed
 *  share), with any leading app label(s) stripped. Returns ``host``
 *  unchanged when it carries no coordinate label (a non-workspace host), so
 *  the derivation degrades safely. */
export function workspaceHostCoordinate(host: string): string {
  const labels = host.split(".");
  const coordinateIndex = labels.findIndex((label) => WORKSPACE_COORDINATE_LABEL.test(label));
  return coordinateIndex < 0 ? host : labels.slice(coordinateIndex).join(".");
}

/** Whether ``host`` is a workspace's: some hostname label of it starts a workspace coordinate. */
export function hasWorkspaceCoordinate(host: string): boolean {
  return host.split(".").some((label) => WORKSPACE_COORDINATE_LABEL.test(label));
}

/**
 * What the shell says about the frame it created: the client, the window, its desktop, the app
 * the window belongs to, the path the window is at, whether the shell can open Imbue Studio's bug report, whether
 * the Imbue Studio chrome around the shell opens its settings for the files shared from the user's computer and its
 * workspace settings and draws coach marks on its own controls (desktop-interface contracts.md section 7), whether
 * it draws a native right-click menu, whether the window is being viewed on somebody else's desktop, and which load
 * of the shell page sent it. The client id is required; a text field the shell does not send, a page reads as "",
 * and a flag it does not send, as false.
 */
export interface ShellHandshake {
  clientId: string;
  windowId: string;
  desktopId: string;
  app: string;
  path: string;
  canReportBug: boolean;
  opensLocalFiles: boolean;
  opensWorkspaceSettings: boolean;
  showsCoachMarks: boolean;
  /** Whether the chrome said it relays no provider sign-in, so a page that signs in opens the provider's page
   *  itself and asks for no relay. False under a chrome that relays, and under one that never said. */
  declinesProviderRelay: boolean;
  /** Whether the chrome said it held the microphone back from the workspace's frame and asks the user for it when a
   *  page asks (``minds:request-microphone``). False under a chrome that gave the frame the microphone, and under
   *  one that never said. */
  grantsMicrophoneOnRequest: boolean;
  /** Whether a native menu shows for a right-click the page leaves alone (element-reference-menu plan section 11):
   *  the Imbue Studio desktop app's, or the browser's when the shell is in a browser tab. The element menu then
   *  leaves it those on text being edited, the selection, plain links and, on macOS, text. */
  drawsContextMenus: boolean;
  /** Whether the window is being looked at on somebody else's desktop (the multiplayer spec, section 8.3): the page
   *  is inert there, and one that attaches to something shared (a terminal's tmux session) attaches as a viewer. */
  isViewing: boolean;
  /** The shell page's load, the same in every handshake it sends: a different one means the shell started again. */
  shellId: string;
}

/**
 * What a page can do beyond the base contract. A page that handles `shell:navigate` in place
 * declares `navigation: true` and gives `onNavigate`; a shell then asks it to move rather than
 * reloading its frame. A page that owns the close chord (a browser closing one of its own
 * tabs) declares `closeChord: true` and gives `onCloseRequest`; a shell then only sends
 * `shell:close-request` and leaves the window open.
 */
export interface ShellCapabilities {
  navigation: boolean;
  closeChord: boolean;
}

/** What an open does when a page of this app at the same path is already showing. */
export type OpenIfPresent = "focus" | "new";

export interface ShellConnectionHandlers {
  onHandshake?: (handshake: ShellHandshake) => void;
  onShown?: () => void;
  onHidden?: () => void;
  onCloseRequest?: () => void;
  onNavigate?: (path: string) => void;
  /** `isPreview`: the shell shows the theme without having saved it; a page wears it and does not remember it.
   *  `workspaceColor`: the revision of the workspace colour's keys the theme wears, "" when it takes none, null from
   *  a shell that does not say (docs/system/blueprint/design-system-rollout/). */
  onTheme?: (theme: string, revision: string, isPreview: boolean, workspaceColor: string | null) => void;
  /** Somebody changed a keybinding; re-fetch the resolved chords from this app's own backend. */
  onKeybindingsChanged?: () => void;
  /** The shell hands over files to attach to what the page is composing. Answer whether they were taken: the shell
   *  is told so, and sends a hand-over that was not taken again (the page may not be ready for it yet). */
  onAttachFiles?: (files: readonly File[]) => boolean;
  /** The shell raised this page's window and asks it to take the keyboard (``terminalFocus.ts``'s request, posted
   *  again a beat later in case the page was still loading); put it where typing belongs. */
  onFocusRequest?: () => void;
  /** The shell's answer to ``avatarFlight``: whether it took the flight, and draws the character from now on. */
  onAvatarFlightTaken?: (isTaken: boolean) => void;
  capabilities?: ShellCapabilities;
}

/** Which part of the Getting Started page was used: a "Start something" tile, a template's or an app's detail page
 *  opened, one of a detail page's two actions, or its link to the repository the template or app is published
 *  from. */
export type GettingStartedActionKind =
  | "start_tile"
  | "template_opened"
  | "template_adopted"
  | "template_new_workspace"
  | "app_opened"
  | "app_added"
  | "app_new_workspace"
  | "template_repository_opened"
  | "app_repository_opened";

/** What a ``shell:onboarding-activity`` reports: a click on an entry of the onboarding checklist (the item's id, and
 *  whether it was done when clicked), or a use of the Getting Started page (which part, and the tile's key or the
 *  template catalog's own id of the entry: lowercase letters, digits, ``-`` and ``_``, at most 64). */
export type ShellOnboardingActivity =
  | { readonly kind: "checklist_item_clicked"; readonly itemId: string; readonly isDone: boolean }
  | {
      readonly kind: "getting_started_action";
      readonly actionKind: GettingStartedActionKind;
      readonly actionKey: string;
    };

export interface ShellConnection {
  /** Whether anything frames this page; a top-level visit has no shell to talk to. */
  readonly isFramed: boolean;
  /** Whether a shell frames this page: its handshake has arrived. */
  hasShell(): boolean;
  /** Tell the shell this page received focus. */
  focused(): void;
  /** Report where this page is now (a path under the app's origin) and what it is called. */
  location(path: string, title: string): void;
  /** Ask the shell to open a page of this app at a path beside this one. */
  openPath(path: string, ifPresent: OpenIfPresent): void;
  /** Ask the shell to start something with ``text``: its launcher's primary text action (the main chat on a stock
   *  machine). Settles as ``askAgent`` does. */
  startWithText(text: string): Promise<StartOutcome>;
  /** Ask the shell to send ``text`` to an agent as a message about this page's app, run through the assist flow
   *  (the shell puts ``assistRequest``'s lead in front of it): to the chat about the app, shown beside this page's
   *  window, or through its launcher's primary text action (the main chat on a stock machine) when the app is
   *  internal, no app takes an ask, or ``delivery`` says so. Settles on the shell's answer; as not answered at once
   *  without a shell, when a handshake from a shell that started again comes first (it forgot the request), and on
   *  ``disconnect``, after which no answer is heard, so a later call settles at once too. A failure is the shell's
   *  to tell: it toasts it. */
  askAgent(text: string, delivery?: AskDelivery): Promise<StartOutcome>;
  /** Whether "Report a bug" would do anything: the shell's latest handshake said ``canReportBug``. */
  canReportBug(): boolean;
  /** Ask the shell to open Imbue Studio's bug report about ``failure``, which the report carries. */
  reportBug(failure: ReportedFailure): void;
  /** Ask the shell to draft ``text`` into a chat's composer, unsent (the chat on screen on a stock machine). */
  draftText(text: string): void;
  /** Ask the shell to show ``text`` as a one-button card at ``place``: under a control of the Imbue Studio chrome,
   *  ringed while the card is up, or said by the agent's avatar. */
  showCoachCard(text: string, place: ShellCoachCardPlace): void;
  /** Say whether an agent is working in what this page shows. */
  agentWorking(isWorking: boolean): void;
  /** Say whether this page holds the workspace's avatar out of sight, drawing the agent's character itself. */
  avatarHold(isHeld: boolean): void;
  /** Ask the shell to fly the agent's character this page draws in ``box`` into the workspace's avatar; the shell's
   *  answer comes to ``onAvatarFlightTaken``. */
  avatarFlight(box: PageBox): void;
  /** Say whether the first run's provider page is still owed to this workspace's owner. */
  firstRunProviderStep(isPending: boolean): void;
  /** Say whether the workspace's first conversation is still following its script, and whether it ended asking to
   *  see what Studio can do. */
  firstConversationStep(isPending: boolean, isTourAsked: boolean): void;
  /** Ask the shell to run its show-around tour from the first card. */
  startTour(): void;
  /** Tell the shell what a person did with an onboarding surface, for its activity log. */
  reportOnboardingActivity(activity: ShellOnboardingActivity): void;
  /** Keep the shell told how tall ``content`` is (``SHELL_CONTENT_HEIGHT``) until the page disconnects, so the page of
   *  a window whose app declares ``fits_content_height`` is drawn as tall as its content, the window's chrome added.
   *  ``content`` holds all of the page's content at its own height: never an element sized to the window, whose
   *  height would follow the window's. A later call watches its own element instead. */
  reportContentHeight(content: Element): void;
  /** Send the shell a message for the apps registered for ``type``, with ``fields`` as its own fields. */
  sendMessage(type: string, fields: Readonly<Record<string, unknown>>): void;
  /** Ask the shell to open a local URL (as the window of the app on its ``<label>.localhost`` host or at its port, else
   *  in the workspace's browser), an address of the workspace's apps (or another workspace's) as a window, a ``file:``
   *  URL in Files, or an external web, ``mailto:``, ``tel:`` or custom-scheme link in the app registered for it, else
   *  outside the workspace. */
  openLink(url: string): void;
  /** Stop listening to the shell. */
  disconnect(): void;
}

/** Raised when a page's handlers and its declared capabilities disagree. */
export class ShellContractError extends Error {}

const DEFAULT_CAPABILITIES: ShellCapabilities = { navigation: false, closeChord: false };

function optionalString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function readHandshake(data: Record<string, unknown>): ShellHandshake | null {
  const {
    clientId,
    windowId,
    desktopId,
    app,
    path,
    canReportBug,
    opensLocalFiles,
    opensWorkspaceSettings,
    showsCoachMarks,
    declinesProviderRelay,
    grantsMicrophoneOnRequest,
    drawsContextMenus,
    isViewing,
    shellId,
  } = data;
  if (typeof clientId !== "string" || clientId === "") return null;
  return {
    clientId,
    windowId: optionalString(windowId),
    desktopId: optionalString(desktopId),
    app: optionalString(app),
    path: optionalString(path),
    canReportBug: canReportBug === true,
    opensLocalFiles: opensLocalFiles === true,
    opensWorkspaceSettings: opensWorkspaceSettings === true,
    showsCoachMarks: showsCoachMarks === true,
    declinesProviderRelay: declinesProviderRelay === true,
    grantsMicrophoneOnRequest: grantsMicrophoneOnRequest === true,
    drawsContextMenus: drawsContextMenus === true,
    isViewing: isViewing === true,
    shellId: optionalString(shellId),
  };
}

function checkedCapabilities(handlers: ShellConnectionHandlers): ShellCapabilities {
  const capabilities = handlers.capabilities ?? DEFAULT_CAPABILITIES;
  const hasNavigateHandler = handlers.onNavigate !== undefined;
  if (hasNavigateHandler !== capabilities.navigation) {
    throw new ShellContractError(
      "a page that handles shell:navigate declares capabilities.navigation: true, and one that declares it gives onNavigate",
    );
  }
  if (capabilities.closeChord && handlers.onCloseRequest === undefined) {
    throw new ShellContractError("a page that declares capabilities.closeChord: true gives onCloseRequest");
  }
  return capabilities;
}

function readTheme(
  message: Record<string, unknown>,
): { theme: string; revision: string; isPreview: boolean; workspaceColor: string | null } | null {
  if (typeof message.theme !== "string") return null;
  return {
    theme: message.theme,
    revision: typeof message.revision === "string" ? message.revision : "",
    isPreview: message.isPreview === true,
    workspaceColor: typeof message.workspaceColor === "string" ? message.workspaceColor : null,
  };
}

/**
 * Follow the shell's `shell:theme` without connecting to it: for the page kit, which runs beside whatever
 * `connectToShell` the page makes itself. Answers a function that stops following.
 */
export function followShellTheme(
  onTheme: (theme: string, revision: string, isPreview: boolean, workspaceColor: string | null) => void,
): () => void {
  const boundWindow = window;
  if (boundWindow.parent === boundWindow) return () => undefined;

  function onMessage(event: MessageEvent): void {
    if (event.source !== boundWindow.parent) return;
    const data: unknown = event.data;
    if (data === null || typeof data !== "object") return;
    const message = data as Record<string, unknown>;
    if (message.type !== SHELL_THEME) return;
    const theme = readTheme(message);
    if (theme !== null) onTheme(theme.theme, theme.revision, theme.isPreview, theme.workspaceColor);
  }

  boundWindow.addEventListener("message", onMessage);
  return () => boundWindow.removeEventListener("message", onMessage);
}

/** The browser's own schemes a framed page hands on when a link to them is clicked, as it does every custom-scheme
 *  link; any other (``javascript:``, ``blob:``, ``data:``) is left to the page. */
const HANDED_ON_SCHEMES: ReadonlySet<string> = new Set(["http:", "https:", "file:", "mailto:", "tel:"]);

function isHandedOn(url: URL): boolean {
  return HANDED_ON_SCHEMES.has(url.protocol) || isCustomSchemeUrl(url);
}
const PRIMARY_BUTTON = 0;
const MIDDLE_BUTTON = 1;

/** How often at most the page reports input (``shell:input``): activity is measured in minutes, so a report every
 *  20 seconds loses nothing and keeps the message traffic negligible. The shell's page driver throttles its focus
 *  fallback for a page that binds no contract by the same interval. */
export const INPUT_REPORT_INTERVAL_MS = 20_000;

/** The link a click landed in, if any (through shadow roots too). */
function clickedLink(event: MouseEvent): HTMLAnchorElement | HTMLAreaElement | null {
  for (const target of event.composedPath()) {
    if ((target instanceof HTMLAnchorElement || target instanceof HTMLAreaElement) && target.hasAttribute("href")) {
      return target;
    }
  }
  return null;
}

function isModifiedClick(event: MouseEvent): boolean {
  return event.button === MIDDLE_BUTTON || event.metaKey || event.ctrlKey || event.shiftKey;
}

/** Whether a click asks for another window rather than this page: a middle or modified click, or a link that names
 *  another browsing context (``_top`` and ``_parent`` included, which would take the shell's page). */
function isNewWindowClick(event: MouseEvent, link: HTMLAnchorElement | HTMLAreaElement): boolean {
  const target = link.target.toLowerCase();
  return isModifiedClick(event) || (target !== "" && target !== "_self");
}

/** Whether ``name`` (a link's ``target``, or a ``window.open`` call's) names a frame of the page itself (an
 *  ``<iframe name>``), which a plain click or the call loads the URL into. */
function namesFrameOfPage(name: string, view: Window): boolean {
  if (name === "" || name.startsWith("_")) return false;
  return Array.from(view.document.querySelectorAll("iframe[name], frame[name]")).some(
    (frame) => frame.getAttribute("name") === name,
  );
}

/** Follow a framed page's link click by the contract's rule (see the module docs); a click the page already handled
 *  (``defaultPrevented``), a download link, a plain click on a link into a frame of the page, or a link to a scheme
 *  the rule does not hand on is left alone. */
function followLinkClick(
  event: MouseEvent,
  view: Window,
  send: (type: string, payload: Record<string, unknown>) => void,
): void {
  if (event.defaultPrevented) return;
  if (event.button !== (event.type === "auxclick" ? MIDDLE_BUTTON : PRIMARY_BUTTON)) return;
  const link = clickedLink(event);
  if (link === null || link.hasAttribute("download")) return;
  if (!isModifiedClick(event) && namesFrameOfPage(link.target, view)) return;
  let url: URL;
  try {
    url = new URL(link.href);
  } catch {
    return;
  }
  if (!isHandedOn(url)) return;
  const isNewWindow = isNewWindowClick(event, link);
  if (url.origin === view.location.origin) {
    if (!isNewWindow) return;
    event.preventDefault();
    send(SHELL_OPEN, { path: `${url.pathname}${url.search}`, ifPresent: "focus" });
    return;
  }
  event.preventDefault();
  send(SHELL_OPEN_LINK, { url: url.href });
}

/** The names a ``getUserMedia`` refusal goes by: the browser's, and an older Chrome's. */
const REFUSAL_NAMES: readonly string[] = ["NotAllowedError", "PermissionDeniedError", "SecurityError"];

/** Whether a failed ``getUserMedia`` asked for the microphone and was refused for want of it in the page's frame:
 *  a refusal of a request for audio that the page's permissions policy does not show allowed, which under a chrome
 *  that held the microphone back is the frame's, where the browser can say nothing of the policy too. */
function isMicrophoneRefusedByFrame(constraints: unknown, error: unknown, document: Document): boolean {
  if (typeof constraints !== "object" || constraints === null) return false;
  const audio: unknown = (constraints as { audio?: unknown }).audio;
  if (audio === undefined || audio === false) return false;
  const name: unknown = typeof error === "object" && error !== null ? (error as { name?: unknown }).name : undefined;
  if (typeof name !== "string" || !REFUSAL_NAMES.includes(name)) return false;
  const policy = (document as Document & { featurePolicy?: { allowsFeature(feature: string): boolean } })
    .featurePolicy;
  try {
    return policy?.allowsFeature("microphone") !== true;
  } catch {
    return true;
  }
}

/** What the shell is sent for a ``window.open(url, windowName)`` a framed page's script calls (see the module docs),
 *  or null for one the browser's own ``window.open`` opens. */
function popupHandedOn(
  url: unknown,
  windowName: unknown,
  view: Window,
): { readonly type: string; readonly payload: Record<string, unknown> } | null {
  if (url === undefined || url === null || String(url) === "") return null;
  const name = windowName === undefined || windowName === null ? "" : String(windowName);
  if (namesFrameOfPage(name, view)) return null;
  let target: URL;
  try {
    target = new URL(String(url), view.location.href);
  } catch {
    return null;
  }
  const openLink = { type: SHELL_OPEN_LINK, payload: { url: target.href } };
  if (name.toLowerCase() === "_self") {
    return isHandedOn(target) && target.origin !== view.location.origin ? openLink : null;
  }
  if (target.protocol === "file:") return openLink;
  if (target.protocol !== "http:" && target.protocol !== "https:") return null;
  if (target.origin === view.location.origin) {
    return { type: SHELL_OPEN, payload: { path: `${target.pathname}${target.search}`, ifPresent: "focus" } };
  }
  const host = target.host.toLowerCase();
  const isOnPageCoordinate =
    hasWorkspaceCoordinate(host) &&
    workspaceHostCoordinate(host) === workspaceHostCoordinate(view.location.host.toLowerCase());
  return !isExternalUrl(target) || isOnPageCoordinate ? openLink : null;
}

/**
 * Connect this page to the shell that frames it. Safe to call on a top-level page: nothing
 * arrives, and every send is a no-op, so an app behaves the same visited directly. Once a
 * shell's handshake arrives, the page's link clicks and script popups follow the contract's rule
 * (see the module docs).
 */
export function connectToShell(handlers: ShellConnectionHandlers): ShellConnection {
  const capabilities = checkedCapabilities(handlers);
  const boundWindow = window;
  const isFramed = boundWindow.parent !== boundWindow;
  let hasShell = false;
  let canReportBug = false;
  let isDisconnected = false;
  let shellId: string | null = null;
  const pendingStarts = new Map<string, (outcome: StartOutcome) => void>();

  function settlePendingStartsAsNotAnswered(): void {
    const pending = Array.from(pendingStarts.values());
    pendingStarts.clear();
    for (const settle of pending) settle(START_NOT_ANSWERED);
  }

  function askToStart(type: string, text: string, delivery: AskDelivery = "app-chat"): Promise<StartOutcome> {
    if (!hasShell || isDisconnected) return Promise.resolve(START_NOT_ANSWERED);
    const requestId = newRequestId();
    const outcome = new Promise<StartOutcome>((settle) => pendingStarts.set(requestId, settle));
    send(type, { text, requestId, ...(delivery === "app-chat" ? {} : { delivery }) });
    return outcome;
  }
  // Whether the chrome held the microphone back from the workspace's frame and asks the user for it on request, as
  // the shell's handshake says for this page.
  let isMicrophoneGrantedOnRequest = false;
  const takenHandOvers = new Set<string>();

  function onMessage(event: MessageEvent): void {
    if (!isFramed || event.source !== boundWindow.parent) return;
    const data: unknown = event.data;
    if (data === null || typeof data !== "object") return;
    const message = data as Record<string, unknown>;
    switch (message.type) {
      case SHELL_HANDSHAKE: {
        const handshake = readHandshake(message);
        if (handshake === null) return;
        hasShell = true;
        canReportBug = handshake.canReportBug;
        if (shellId !== null && handshake.shellId !== shellId) settlePendingStartsAsNotAnswered();
        shellId = handshake.shellId;
        isMicrophoneGrantedOnRequest = handshake.grantsMicrophoneOnRequest;
        sendContentSize();
        handlers.onHandshake?.(handshake);
        return;
      }
      case SHELL_SHOWN:
        handlers.onShown?.();
        return;
      case SHELL_HIDDEN:
        handlers.onHidden?.();
        return;
      case SHELL_CLOSE_REQUEST:
        handlers.onCloseRequest?.();
        return;
      case SHELL_THEME: {
        const theme = readTheme(message);
        if (theme !== null) handlers.onTheme?.(theme.theme, theme.revision, theme.isPreview, theme.workspaceColor);
        return;
      }
      case SHELL_KEYBINDINGS_CHANGED:
        handlers.onKeybindingsChanged?.();
        return;
      case FRAME_FOCUS_REQUEST:
        handlers.onFocusRequest?.();
        return;
      case SHELL_NAVIGATE: {
        const path = message.path;
        if (typeof path === "string") handlers.onNavigate?.(path);
        return;
      }
      case SHELL_START_WITH_TEXT_RESULT:
      case SHELL_ASK_AGENT_RESULT: {
        const requestId = message.requestId;
        if (typeof requestId !== "string") return;
        const settle = pendingStarts.get(requestId);
        pendingStarts.delete(requestId);
        settle?.(readStartOutcome(message));
        return;
      }
      case SHELL_AVATAR_FLIGHT_TAKEN: {
        const isTaken = message.isTaken;
        if (typeof isTaken === "boolean") handlers.onAvatarFlightTaken?.(isTaken);
        return;
      }
      case SHELL_ATTACH_FILES: {
        const { id, files } = message;
        if (typeof id !== "string" || !Array.isArray(files) || handlers.onAttachFiles === undefined) return;
        // A hand-over sent again because its answer was slow is taken once.
        if (!takenHandOvers.has(id)) {
          const taken = files.filter((file): file is File => file instanceof File);
          if (taken.length === 0 || !handlers.onAttachFiles(taken)) return;
          takenHandOvers.add(id);
        }
        send(SHELL_FILES_ATTACHED, { id });
        return;
      }
      case SHELL_LOCATE_TOUR_TARGET: {
        const target = SHELL_TOUR_TARGETS.find((known) => known === message.target);
        if (target !== undefined) {
          send(SHELL_TOUR_TARGET, { target, box: tourTargetBox(boundWindow.document, target) });
        }
        return;
      }
      default:
        return;
    }
  }

  function send(type: string, payload: Record<string, unknown>): void {
    if (!isFramed) return;
    boundWindow.parent.postMessage({ type, ...payload }, "*");
  }

  // Input inside the page never bubbles to the shell's window, so the page reports it (the multiplayer spec,
  // section 4.3): at most one message per interval, which is plenty for an active/idle call measured in minutes.
  let lastInputReportAt = 0;
  const onInput = (): void => {
    const now = Date.now();
    if (now - lastInputReportAt < INPUT_REPORT_INTERVAL_MS) return;
    lastInputReportAt = now;
    send(SHELL_INPUT, {});
  };

  // Every handshake is answered with the watched element's last measured size: a shell that greets the page again
  // may have come since that size last changed.
  let contentObserver: ResizeObserver | null = null;
  let contentSize: { height: number; width: number } | null = null;
  function sendContentSize(): void {
    if (hasShell && contentSize !== null) send(SHELL_CONTENT_HEIGHT, contentSize);
  }
  function reportContentHeight(content: Element): void {
    if (!isFramed) return;
    contentObserver?.disconnect();
    contentSize = null;
    contentObserver = new ResizeObserver(() => {
      const { height, width } = content.getBoundingClientRect();
      if (height <= 0 || width <= 0) return;
      contentSize = { height, width };
      sendContentSize();
    });
    // The border box, which getBoundingClientRect measures: a padding or border that changes alone changes it.
    contentObserver.observe(content, { box: "border-box" });
  }

  // On the window, the last stop of a click's bubbling, so the page's own handlers see it first.
  const onLinkClick = (event: MouseEvent): void => {
    if (hasShell) followLinkClick(event, boundWindow, send);
  };
  const nativeOpen = boundWindow.open;
  const routedOpen: typeof boundWindow.open = new Proxy(nativeOpen, {
    apply(target, thisArg, args: unknown[]) {
      const handedOn = hasShell ? popupHandedOn(args[0], args[1], boundWindow) : null;
      if (handedOn === null) return Reflect.apply(target, thisArg, args);
      send(handedOn.type, handedOn.payload);
      return null;
    },
  });

  // Absent where the page is not a secure context.
  const mediaDevices = boundWindow.navigator.mediaDevices as MediaDevices | undefined;
  const nativeGetUserMedia = mediaDevices?.getUserMedia;
  const askingGetUserMedia =
    nativeGetUserMedia === undefined
      ? undefined
      : new Proxy(nativeGetUserMedia, {
          apply(target, thisArg, args: unknown[]) {
            const opening = Reflect.apply(target, thisArg, args) as Promise<MediaStream>;
            return opening.catch((error: unknown) => {
              const isAskable = !hasShell || isMicrophoneGrantedOnRequest;
              if (isAskable && isMicrophoneRefusedByFrame(args[0], error, boundWindow.document)) {
                send(REQUEST_MICROPHONE, {});
              }
              throw error;
            });
          },
        });

  boundWindow.addEventListener("message", onMessage);
  if (isFramed) {
    boundWindow.addEventListener("click", onLinkClick);
    boundWindow.addEventListener("auxclick", onLinkClick);
    for (const type of ["pointerdown", "keydown"]) {
      boundWindow.addEventListener(type, onInput, { capture: true, passive: true });
    }
    boundWindow.open = routedOpen;
    if (mediaDevices !== undefined && askingGetUserMedia !== undefined) mediaDevices.getUserMedia = askingGetUserMedia;
  }
  send(SHELL_CAPABILITIES, { navigation: capabilities.navigation, closeChord: capabilities.closeChord });
  return {
    isFramed,
    hasShell: () => hasShell,
    focused: () => send(SHELL_FOCUSED, {}),
    location: (path: string, title: string) => send(SHELL_LOCATION, { path, title }),
    openPath: (path: string, ifPresent: OpenIfPresent) => send(SHELL_OPEN, { path, ifPresent }),
    startWithText: (text: string) => askToStart(SHELL_START_WITH_TEXT, text),
    askAgent: (text: string, delivery?: AskDelivery) => askToStart(SHELL_ASK_AGENT, text, delivery),
    canReportBug: () => canReportBug,
    reportBug: (failure: ReportedFailure) =>
      send(SHELL_REPORT_BUG, { message: failure.message, details: failure.details }),
    draftText: (text: string) => send(SHELL_DRAFT_TEXT, { text }),
    showCoachCard: (text: string, place: ShellCoachCardPlace) => send(SHELL_SHOW_COACH_CARD, { text, ...place }),
    agentWorking: (isWorking: boolean) => send(SHELL_AGENT_WORKING, { isWorking }),
    avatarHold: (isHeld: boolean) => send(SHELL_AVATAR_HOLD, { isHeld }),
    avatarFlight: (box: PageBox) =>
      send(SHELL_AVATAR_FLIGHT, { box: { left: box.left, top: box.top, width: box.width, height: box.height } }),
    firstRunProviderStep: (isPending: boolean) => send(SHELL_FIRST_RUN_PROVIDER_STEP, { isPending }),
    firstConversationStep: (isPending: boolean, isTourAsked: boolean) =>
      send(SHELL_FIRST_CONVERSATION_STEP, { isPending, isTourAsked }),
    startTour: () => send(SHELL_START_TOUR, {}),
    reportOnboardingActivity: (activity: ShellOnboardingActivity) => send(SHELL_ONBOARDING_ACTIVITY, { ...activity }),
    reportContentHeight,
    sendMessage: (type: string, fields: Readonly<Record<string, unknown>>) =>
      send(SHELL_MESSAGE, { message: { ...fields, type } }),
    openLink: (url: string) => send(SHELL_OPEN_LINK, { url }),
    disconnect: () => {
      boundWindow.removeEventListener("message", onMessage);
      boundWindow.removeEventListener("click", onLinkClick);
      boundWindow.removeEventListener("auxclick", onLinkClick);
      for (const type of ["pointerdown", "keydown"]) {
        boundWindow.removeEventListener(type, onInput, { capture: true });
      }
      if (boundWindow.open === routedOpen) boundWindow.open = nativeOpen;
      if (
        mediaDevices !== undefined &&
        nativeGetUserMedia !== undefined &&
        mediaDevices.getUserMedia === askingGetUserMedia
      ) {
        mediaDevices.getUserMedia = nativeGetUserMedia;
      }
      contentObserver?.disconnect();
      isDisconnected = true;
      settlePendingStartsAsNotAnswered();
    },
  };
}

/** A failure an agent is asked about: ``whatFailed`` is what the person was shown, a sentence or a stem as
 *  ``failureSentence`` takes ("This window couldn't be closed"), and ``details`` what went wrong underneath it (a
 *  status, a server's text, command output), handed on verbatim; null when there is none. ``instruction`` says what
 *  the agent is to do about it where that is not to find and fix a fault (start a stopped app, free up space, do what
 *  the person was trying to). */
export interface AgentFixRequest {
  readonly whatFailed: string;
  readonly details: string | null;
  readonly instruction?: string;
  /** What the person was shown, for the task's lead: a failure unless the ask is about a notice that reports none
   *  (an update's rollback that ended and leaves a step to do). */
  readonly shown?: "failure" | "notice";
}

/** What an agent is told to do about a failure that names nothing more specific. */
export const AGENT_FIX_INSTRUCTION =
  "Find out why it failed and fix it, then tell the user what was wrong and what you changed.";

/** A Markdown fence for ``text`` that no run of backticks inside it can close. */
function fenceFor(text: string): string {
  const longestRun = Math.max(0, ...Array.from(text.matchAll(/`+/g), (run) => run[0].length));
  return "`".repeat(Math.max(3, longestRun + 1));
}

/** The one task every "Ask an agent ..." button gives the agent: what the person was shown, the details as they
 *  are, and what to do about it, said by Imbue Studio about the user rather than as the user, who did not write it.
 *  The shell words its own asks with it too. */
export function agentFixTask({ whatFailed, details, instruction, shown }: AgentFixRequest): string {
  const stem = whatFailed.trim();
  const sentence = /[.!?]$/.test(stem) ? stem : `${stem}.`;
  const parts = [
    shown === "notice"
      ? `Imbue Studio showed the user this notice: ${sentence}`
      : `Imbue Studio showed the user this failure: ${sentence}`,
  ];
  if (details !== null && details.trim() !== "") {
    const fence = fenceFor(details);
    parts.push(`Details:\n${fence}\n${details}\n${fence}`);
  }
  parts.push(instruction ?? AGENT_FIX_INSTRUCTION);
  return parts.join("\n\n");
}

/** The command that starts the workspace's assist flow (``.agents/skills/assist``), which diagnoses a failure, fixes
 *  it, and reports a fault in built-in code to Imbue. Every ask of an agent is sent behind it. */
export const ASSIST_COMMAND = "/assist";

/** Where an ask was pressed: the app, and the window of it (null for an ask no window made, a toast's). An agent
 *  can name the window to ``workspace-layout`` by its id. */
export interface AskOrigin {
  readonly appName: string;
  readonly appDisplayName: string;
  readonly windowId: string | null;
}

/** ``request`` as the message an ask sends: the assist command, which a chat only runs when its message starts with
 *  it, then where the ask came from when ``origin`` says, which the request's own text does not. The shell writes
 *  this for every ask that passes through it; only an ask that reaches a chat some other way calls it itself. */
export function assistRequest(request: string, origin: AskOrigin | null = null): string {
  if (origin === null) return `${ASSIST_COMMAND} ${request}`;
  const window = origin.windowId === null ? "" : `, window \`${origin.windowId}\``;
  const about = `This is about the ${origin.appDisplayName} app (\`${origin.appName}\`${window}).`;
  return `${ASSIST_COMMAND} ${about}\n\n${request}`;
}

/** Where an ask goes: to the chat about the app it was pressed in (``app-chat``, the default), to the main chat
 *  whatever the app (``main-chat``: an ask a new chat could not serve, such as one to free up disk space), or into a
 *  chat's message box unsent (``draft``: what a person is offered when an ask could not be sent). */
export type AskDelivery = "app-chat" | "main-chat" | "draft";

/** "Ask an agent to fix this": send an agent a message asking it to fix ``failure``, through the shell's
 *  ``shell:ask-agent`` (a page passes its connection; the shell, which is not framed, its own ``askAgent``). The
 *  message goes to the chat about the app the failure was in, so the agent that knows the app takes it, unless
 *  ``delivery`` says otherwise. Settles once the chat's window opened or the ask failed; the shell toasts a refused
 *  ask, with "Draft it in a chat" and "Report a bug" where it owes help. */
export function askAgentToFix(
  asker: Pick<ShellConnection, "askAgent">,
  failure: AgentFixRequest,
  delivery?: AskDelivery,
): Promise<StartOutcome> {
  return asker.askAgent(agentFixTask(failure), delivery);
}

/** A failure as a surface shows it: its sentence, what goes behind "See details" (null when nothing), and whether it
 *  owes the person more help than its own words give. */
export interface ShownFailure {
  readonly message: string;
  readonly details: string | null;
  /** False where trying again is the whole remedy (nothing answered), where the server refused by a rule of its own
   *  and wrote no sentence about it (a 4xx with a reason), and where it called its refusal routine. A surface keeps
   *  a failure that owes help on screen and offers an agent for it. */
  readonly isHelpOwed: boolean;
}

/** How a ``startWithText`` or an ``askAgent`` went: the window opened, or the failure the shell told. */
export type StartOutcome = { readonly isOpened: true } | { readonly isOpened: false; readonly failure: ShownFailure };

/** What a change nothing answered says, here since this module imports nothing (``models/failure.ts`` takes it from
 *  here). Never "nothing was changed": a gateway status can arrive after the request was carried out, and a
 *  connection that dropped after the request was sent looks the same as one that never opened. */
export const CHANGE_NOT_ANSWERED_SENTENCE = "The workspace didn't answer. This may not have gone through.";

const START_NOT_ANSWERED: StartOutcome = {
  isOpened: false,
  failure: { message: CHANGE_NOT_ANSWERED_SENTENCE, details: null, isHelpOwed: false },
};

/** A request id no other page under the same chat root is likely to pick: the root hands every answer to all of its
 *  inner pages. */
function newRequestId(): string {
  return Array.from(crypto.getRandomValues(new Uint32Array(4)), (part) => part.toString(16)).join("");
}

/** The outcome a ``shell:start-with-text-result`` or a ``shell:ask-agent-result`` carries; one that says it failed
 *  without a readable failure shows the not-answered sentence's caution rather than nothing. */
function readStartOutcome(message: Readonly<Record<string, unknown>>): StartOutcome {
  if (message.isOpened === true) return { isOpened: true };
  const failure = message.failure;
  if (failure === null || typeof failure !== "object") return START_NOT_ANSWERED;
  const { message: sentence, details, isHelpOwed } = failure as Record<string, unknown>;
  if (typeof sentence !== "string" || sentence.trim() === "") return START_NOT_ANSWERED;
  return {
    isOpened: false,
    failure: {
      message: sentence,
      details: typeof details === "string" ? details : null,
      isHelpOwed: isHelpOwed === true,
    },
  };
}

/** The failure a "Report a bug" is about: the sentence the user saw, and what was behind its "See details" (null when
 *  nothing was). */
export interface ReportedFailure {
  readonly message: string;
  readonly details: string | null;
}

/** The failure a page's ``shell:report-bug`` carries, or null when its payload holds none in that shape. */
export function reportedFailureOf(payload: Readonly<Record<string, unknown>>): ReportedFailure | null {
  const { message, details } = payload;
  if (typeof message !== "string" || message.trim() === "") return null;
  if (details !== null && details !== undefined && typeof details !== "string") return null;
  return { message, details: details ?? null };
}

/** The text a bug report carries for ``failure``: the sentence the user saw, then everything under it (the shape
 *  Imbue Studio's own reports carry). */
export function bugReportText({ message, details }: ReportedFailure): string {
  return details === null || details.trim() === "" ? message : `${message}\n\n${details}`;
}

/** The words of a failure's buttons, here since this module draws them too (``mountFailureState``). */
export const ASK_AGENT_TO_FIX_LABEL = "Ask an agent to fix this";
export const ASKING_AN_AGENT_LABEL = "Asking an agent…";
/** What a refused ask's toast offers: the same request left unsent in a chat's message box, for the person to send. */
export const DRAFT_ASK_LABEL = "Draft it in a chat";
/** The button a failure that owes help carries where no agent can be asked, and a refused ask's toast. */
export const REPORT_A_BUG_LABEL = "Report a bug";

/** The variant of a failure surface's button (a toast's, a failure state's): its first button is primary and the rest
 *  secondary, none bare, in the dark surface's pair on the inverse surface (a toast, a dark cover), where the
 *  workspace colour may not read. The page kit draws the same names as ``data-variant``. */
export function failureButtonVariant(
  isFirst: boolean,
  isOnInverse: boolean,
): "primary" | "secondary" | "primary-inverse" | "secondary-inverse" {
  if (isOnInverse) return isFirst ? "primary-inverse" : "secondary-inverse";
  return isFirst ? "primary" : "secondary";
}

/** The surface's own way out of a failure, offered first ("Try again", "Start", "Reload"). */
export interface FailureStateAction {
  readonly label: string;
  readonly onclick: () => void;
}

/** What a page shows for a render that failed (``mountFailureState``, and the library's ``FailureState``). */
export interface PageFailureState {
  /** The failure: its one sentence, what goes behind "See details", and whether it owes help (the remedies). */
  readonly failure: ShownFailure;
  /** What the agent is asked, where that is more than the failure's own sentence and details. */
  readonly request?: AgentFixRequest;
  /** The ask button's words where the request names what the agent is to do ("Ask an agent to rebuild it"). */
  readonly askLabel?: string;
  readonly action?: FailureStateAction | null;
  /** Further ways out of the surface's own ("Switch provider", "Remove this chat"), drawn after ``action`` and before
   *  the remedies, in the order given. */
  readonly moreActions?: readonly FailureStateAction[];
  /** Inside a section, a sidebar, a column or a dialog body: left-aligned, at caption size. Otherwise the state is
   *  centred in the space it fills, as an empty page's is. */
  readonly inline?: boolean;
  /** The state is the whole page (a page its server writes only to say what failed): as tall as the window, centred
   *  in it. Not for a state inside a section or a sized container. */
  readonly fillsWindow?: boolean;
  /** Offer no agent: the ask would go through what failed (the chat app's own server not answering). */
  readonly isAgentWithheld?: boolean;
  /** Drawn on the inverse surface (a dark cover): the inverse content colours, and the buttons in the dark surface's
   *  pair (``failureButtonVariant``). */
  readonly onInverse?: boolean;
}

export interface MountedFailureState {
  /** Show what the connection allows now: a page calls it on each handshake. */
  redraw(): void;
}

function failureStateButton(
  document: Document,
  className: string,
  label: string,
  variant: ReturnType<typeof failureButtonVariant>,
): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.dataset.variant = variant;
  button.dataset.size = "sm";
  button.textContent = label;
  return button;
}

/** The page kit's "See details" holding ``details``, or null when there is nothing to show. */
function seeDetailsElement(document: Document, details: string | null): HTMLDetailsElement | null {
  if (details === null || details.trim() === "") return null;
  const element = document.createElement("details");
  element.className = "see-details";
  const summary = document.createElement("summary");
  summary.textContent = "See details";
  const text = document.createElement("pre");
  text.className = "see-details-text";
  text.textContent = details;
  element.append(summary, text);
  return element;
}

/** The remedies of a failure that owes help, by the rule the library's ``FailureRemedies`` and ``Toasts`` follow: the
 *  agent while a shell frames the page, else "Report a bug" where the shell's latest handshake says one can open. */
function offeredRemedies(
  connection: Pick<ShellConnection, "hasShell" | "canReportBug">,
  failure: ShownFailure,
  isAgentWithheld: boolean,
): { readonly canAsk: boolean; readonly canReport: boolean } {
  const canAsk = failure.isHelpOwed && !isAgentWithheld && connection.hasShell();
  return { canAsk, canReport: failure.isHelpOwed && !canAsk && connection.canReportBug() };
}

/**
 * The in-page failure state for a page without Mithril (a page its server writes whole, which imports this module from
 * ``/_static/app_contract.js``), drawn into ``root`` (whose children it replaces) as the page kit's ``.failure-state``:
 * the failure's sentence, its "See details", the page's own action, and the remedies of a failure that owes help:
 * "Ask an agent to fix this" while a shell frames the page (reading "Asking an agent…", disabled, until the shell
 * answers; the shell toasts a refused ask), else "Report a bug" where the shell's latest handshake says one can open.
 */
export function mountFailureState(
  root: HTMLElement,
  connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug">,
  state: PageFailureState,
): MountedFailureState {
  const document = root.ownerDocument;
  const {
    failure,
    action = null,
    inline = false,
    fillsWindow = false,
    isAgentWithheld = false,
    onInverse = false,
    moreActions = [],
  } = state;
  const request = state.request ?? { whatFailed: failure.message, details: failure.details };
  const askLabel = state.askLabel ?? ASK_AGENT_TO_FIX_LABEL;

  const container = document.createElement("div");
  container.className = [
    "failure-state",
    inline ? "failure-state--inline" : fillsWindow ? "failure-state--window" : "",
    onInverse ? "failure-state--inverse" : "",
  ]
    .filter((name) => name !== "")
    .join(" ");
  const message = document.createElement("p");
  message.className = `failure-state-message ${inline ? "type-caption" : "type-body"}`;
  message.textContent = failure.message;
  container.append(message);
  const details = seeDetailsElement(document, failure.details);
  if (details !== null) container.append(details);
  const actions = document.createElement("div");
  actions.className = "failure-state-actions";

  // The surface's own ways out lead where there are any, the first primary; else the remedy does.
  const waysOut = [...(action === null ? [] : [action]), ...moreActions];
  const remedyVariant = failureButtonVariant(waysOut.length === 0, onInverse);
  const wayOutButtons = waysOut.map((wayOut, index) => {
    const button = failureStateButton(
      document,
      "failure-state-action",
      wayOut.label,
      failureButtonVariant(index === 0, onInverse),
    );
    button.addEventListener("click", () => wayOut.onclick());
    return button;
  });
  const ask = failureStateButton(document, "ask-agent-to-fix", askLabel, remedyVariant);
  const report = failureStateButton(document, "report-bug", REPORT_A_BUG_LABEL, remedyVariant);
  report.insertAdjacentHTML("afterbegin", icon("bug", { size: 16 }));
  let isAsking = false;

  function redraw(): void {
    const { canAsk, canReport } = offeredRemedies(connection, failure, isAgentWithheld);
    ask.disabled = isAsking;
    ask.textContent = isAsking ? ASKING_AN_AGENT_LABEL : askLabel;
    const shown = [...wayOutButtons, canAsk ? ask : null, canReport ? report : null].filter(
      (button): button is HTMLButtonElement => button !== null,
    );
    actions.replaceChildren(...shown);
    if (shown.length === 0) actions.remove();
    else if (actions.parentNode !== container) container.append(actions);
  }

  ask.addEventListener("click", () => {
    if (isAsking || !connection.hasShell()) return;
    isAsking = true;
    redraw();
    void askAgentToFix(connection, request).then(() => {
      isAsking = false;
      redraw();
    });
  });
  report.addEventListener("click", () => connection.reportBug({ message: failure.message, details: failure.details }));
  root.replaceChildren(container);
  redraw();
  return { redraw };
}

/** A failed action a page without Mithril tells in a lasting toast (``mountToast``). */
export interface PageToast {
  /** The failure: its one sentence, what goes behind "See details", and whether it owes help (the remedies). */
  readonly failure: ShownFailure;
  /** What the agent is asked, where that is more than the failure's own sentence and details. */
  readonly request?: AgentFixRequest;
  /** A way out offered first; pressing it dismisses the toast. Leave it out where the control that failed is still on
   *  the page to press again. */
  readonly action?: FailureStateAction | null;
  /** Offer no agent: the ask would go through what failed. */
  readonly isAgentWithheld?: boolean;
}

export interface MountedToast {
  /** Raise ``toast`` in place of the one up, if any. */
  show(toast: PageToast): void;
  /** Take the toast down: what it reported is over. */
  dismiss(): void;
  /** Show what the connection allows now: a page calls it on each handshake. */
  redraw(): void;
}

/**
 * The lasting toast of a page without Mithril, the plain-DOM sibling of the library's ``Toasts``, drawn in ``root`` (a
 * live region at the foot of the page, kept mounted while empty) as the page kit's ``.toasts`` and ``.toast``: one
 * toast at a time, its sentence beside a close button, its "See details", the page's action, and the remedies of a
 * failure that owes help, by ``mountFailureState``'s rule, the first of them primary and the rest secondary in the dark
 * surface's pair. The ask reads "Asking an agent…", disabled, until the shell answers; a delivered ask takes the toast
 * down, and a refused one leaves it up (the shell toasts the refusal).
 */
export function mountToast(
  root: HTMLElement,
  connection: Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug">,
): MountedToast {
  const document = root.ownerDocument;
  root.classList.add("toasts");
  root.setAttribute("role", "status");
  root.setAttribute("aria-live", "polite");
  let redrawShown: (() => void) | null = null;

  function dismiss(): void {
    redrawShown = null;
    root.replaceChildren();
  }

  function show(toast: PageToast): void {
    const { failure, action = null, isAgentWithheld = false } = toast;
    const request = toast.request ?? { whatFailed: failure.message, details: failure.details };

    const element = document.createElement("div");
    element.className = "toast toast--lasting";
    const head = document.createElement("div");
    head.className = "toast-head";
    const message = document.createElement("span");
    message.className = "toast-message";
    message.textContent = failure.message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.dataset.variant = "ghost-inverse";
    close.dataset.shape = "icon";
    close.setAttribute("aria-label", "Dismiss");
    close.insertAdjacentHTML("afterbegin", icon("close", { size: 16 }));
    close.addEventListener("click", dismiss);
    head.append(message, close);
    element.append(head);
    const details = seeDetailsElement(document, failure.details);
    if (details !== null) element.append(details);
    const actions = document.createElement("div");
    actions.className = "toast-actions";

    // Each button's weight is set by where it stands, as the toast redraws.
    const unplaced = failureButtonVariant(false, true);
    const lead = action === null ? null : failureStateButton(document, "toast-action", action.label, unplaced);
    lead?.addEventListener("click", () => {
      dismiss();
      action?.onclick();
    });
    const ask = failureStateButton(document, "toast-action ask-agent-to-fix", ASK_AGENT_TO_FIX_LABEL, unplaced);
    const report = failureStateButton(document, "toast-action report-bug", REPORT_A_BUG_LABEL, unplaced);
    report.insertAdjacentHTML("afterbegin", icon("bug", { size: 16 }));
    let isAsking = false;

    function redraw(): void {
      const { canAsk, canReport } = offeredRemedies(connection, failure, isAgentWithheld);
      ask.disabled = isAsking;
      ask.textContent = isAsking ? ASKING_AN_AGENT_LABEL : ASK_AGENT_TO_FIX_LABEL;
      const shown = [lead, canAsk ? ask : null, canReport ? report : null].filter(
        (button): button is HTMLButtonElement => button !== null,
      );
      // A toast is the inverse surface: whichever button comes first is its primary.
      shown.forEach((button, index) => (button.dataset.variant = failureButtonVariant(index === 0, true)));
      actions.replaceChildren(...shown);
      if (shown.length === 0) actions.remove();
      else if (actions.parentNode !== element) element.append(actions);
    }

    ask.addEventListener("click", () => {
      if (isAsking || !connection.hasShell()) return;
      isAsking = true;
      redraw();
      void askAgentToFix(connection, request).then((outcome) => {
        isAsking = false;
        // A delivered ask has done the toast's job; a later toast in its place stays.
        if (outcome.isOpened && element.parentNode === root) dismiss();
        else redraw();
      });
    });
    report.addEventListener("click", () =>
      connection.reportBug({ message: failure.message, details: failure.details }),
    );
    root.replaceChildren(element);
    redrawShown = redraw;
    redraw();
  }

  return { show, dismiss, redraw: () => redrawShown?.() };
}
