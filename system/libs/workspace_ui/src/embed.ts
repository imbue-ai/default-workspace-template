/**
 * The workspace's single connection to the embedding Imbue Studio chrome.
 *
 * All postMessage traffic with the embedder flows through the vendored Imbue
 * Studio embed contract (see `@minds/embed-contract` and Imbue Studio's
 * `docs/embed-contract.md`); this module owns the one workspace-side endpoint
 * and hands out narrow send/subscribe helpers. Raw `postMessage` /
 * `message`-listener usage anywhere else is forbidden by each frontend's embed
 * ratchets, so the whole boundary stays auditable here.
 *
 * The page behaves identically embedded (iframe under the Imbue Studio chrome) and
 * top-level (a direct share visit): with no embedder, outbound sends simply
 * have no listener and no embedder message ever arrives.
 */

import {
  CLOSE_ACTIVE_TAB,
  OPEN_AI_KEYS_ACK,
  createWorkspaceEndpoint,
  type ContractEndpoint,
  type ContractMessage,
} from "@minds/embed-contract";
import * as embedContract from "@minds/embed-contract";

// A named import of an export the embed_contract snapshot lacks fails
// the rollup build (this repo does not edit system/vendor by hand; the snapshot
// moves with mngr), so these probe the namespace and fall
// back to the literal. A snapshot without the export drops the type it does
// not know at its validator.
export const PERMISSION_RESOLUTIONS: "minds:permission-resolutions" =
  "PERMISSION_RESOLUTIONS" in embedContract ? embedContract.PERMISSION_RESOLUTIONS : "minds:permission-resolutions";
// Workspace -> embedder: open the Imbue Studio shell's Share tab, focused on one app when it names one.
// Payload: { serviceName?, coachMark? }. ``coachMark`` (contract v19) asks the chrome to point a coach mark at one
// control of the tab, and is sent only to an embedder that said ``showsCoachMarks`` with EMBEDDER_CAPABILITIES.
export const OPEN_SHARE_SETTINGS: "minds:open-share-settings" =
  "OPEN_SHARE_SETTINGS" in embedContract ? embedContract.OPEN_SHARE_SETTINGS : "minds:open-share-settings";
/** The controls of the chrome's Share tab an OPEN_SHARE_SETTINGS can ask for a coach mark at. */
export type ShareSettingsCoachMark = "mobile-access";
// Embedder -> workspace: the user opened a chat's notification in the Imbue
// Studio shell; show that chat. Payload: { chatId } (the chat's id, which is its
// first agent's id). No page handles it here: the shell relays it to the app
// whose manifest registers the type.
const FOCUS_CHAT: "minds:focus-chat" = "FOCUS_CHAT" in embedContract ? embedContract.FOCUS_CHAT : "minds:focus-chat";
// Workspace -> embedder: this page's endpoint is listening. Payload:
// { opensLinks, opensCustomSchemeLinks, reportsChatOnScreen, reportsProviderChooserOnScreen } (see
// ReadyAnnouncement). The
// embedder holds a focus-chat ask until it arrives, rather than guessing when
// a freshly-mounted frame's page is live.
export const WORKSPACE_READY: "minds:workspace-ready" =
  "WORKSPACE_READY" in embedContract ? embedContract.WORKSPACE_READY : "minds:workspace-ready";
// Workspace -> embedder (contract v15): this chat's transcript is drawn in a window the user can see. Payload:
// { chatId }. The Imbue Studio creation page keeps its wash over a new workspace until the welcome chat says this.
export const CHAT_ON_SCREEN: "minds:chat-on-screen" =
  "CHAT_ON_SCREEN" in embedContract ? embedContract.CHAT_ON_SCREEN : "minds:chat-on-screen";
// Workspace -> embedder (contract v16): the chat list's provider chooser is drawn in a window the user can see.
// Payload: {}. Accounts are the workspace's, so it names no chat; the Imbue Studio creation page lifts its wash over a
// new workspace with nothing signed in on it, without waiting for the welcome chat.
export const PROVIDER_CHOOSER_ON_SCREEN: "minds:provider-chooser-on-screen" =
  "PROVIDER_CHOOSER_ON_SCREEN" in embedContract
    ? embedContract.PROVIDER_CHOOSER_ON_SCREEN
    : "minds:provider-chooser-on-screen";
// Whether the vendored contract lets a FOCUS_CHAT without a chatId through (v16, the contract that also defines
// PROVIDER_CHOOSER_ON_SCREEN). An older one drops that message before any handler sees it, so the chat root could not
// be raised on entry; the shell promises reportsProviderChooserOnScreen, which covers taking that message, only when
// this holds.
export const IS_CHAT_ROOT_FOCUS_ACCEPTED: boolean = "PROVIDER_CHOOSER_ON_SCREEN" in embedContract;
// Workspace -> embedder (contract v17): whether the first run's provider page covers the workspace. Payload:
// { isPending }. While it does the chrome stays in the first run's cream; when it ends, a chrome that announced
// `washesFirstRunExit` grows the workspace's color over the window, whole after FIRST_RUN_EXIT_COVER_MS, and the
// workspace takes its page down then, under the color.
export const FIRST_RUN_PROVIDER_STEP: "minds:first-run-provider-step" =
  "FIRST_RUN_PROVIDER_STEP" in embedContract ? embedContract.FIRST_RUN_PROVIDER_STEP : "minds:first-run-provider-step";
// The contract's own value where it has one; a chrome that announces `washesFirstRunExit` ships it.
export const FIRST_RUN_EXIT_COVER_MS: number =
  "FIRST_RUN_EXIT_COVER_MS" in embedContract ? embedContract.FIRST_RUN_EXIT_COVER_MS : 560;
// Embedder -> workspace: the user picked a new workspace colour (docs/system/blueprint/design-system-rollout/); the
// shell rereads the primary agent's colour label and every page recolours. Payload: { hex }, worn at once and then
// confirmed against the label, which has the last word. A contract that predates it drops the message, and the shell
// still reads the label when it starts.
export const WORKSPACE_COLOR: "minds:workspace-color" =
  "WORKSPACE_COLOR" in embedContract ? embedContract.WORKSPACE_COLOR : "minds:workspace-color";
// Whether the vendored contract lets WORKSPACE_COLOR through: an older one drops it before any handler sees it.
export const IS_WORKSPACE_COLOR_DELIVERED: boolean = "WORKSPACE_COLOR" in embedContract;
// The pull-out window set (contract v6, the pull-out-window spec), probed the same way.
// Workspace -> embedder: show one pulled-out window in a desktop window of the chrome's own, opened
// if it has none. Payload: { windowId, title, width, height } (the window's rendered size in CSS px).
export const POP_OUT_WINDOW: "minds:pop-out-window" =
  "POP_OUT_WINDOW" in embedContract ? embedContract.POP_OUT_WINDOW : "minds:pop-out-window";
// Workspace -> embedder: a title-bar drag began; the chrome watches the cursor from here and pulls
// the window out once it leaves the chrome's window. Payload: { windowId, title, width, height,
// grabX, grabY } (the size the window renders at, and where inside it the pointer holds it).
export const WINDOW_DRAG_STARTED: "minds:window-drag-started" =
  "WINDOW_DRAG_STARTED" in embedContract ? embedContract.WINDOW_DRAG_STARTED : "minds:window-drag-started";
// Workspace -> embedder: the shell's own end of a watched drag (a release it saw, or Escape).
// Payload: { windowId, isDetached, isCancelled }.
export const WINDOW_DRAG_ENDED: "minds:window-drag-ended" =
  "WINDOW_DRAG_ENDED" in embedContract ? embedContract.WINDOW_DRAG_ENDED : "minds:window-drag-ended";
// Workspace -> embedder: the pulled-out windows of this shell's active desktop, with their titles.
// Payload: { windows: [{ windowId, title }] }.
export const DETACHED_WINDOWS: "minds:detached-windows" =
  "DETACHED_WINDOWS" in embedContract ? embedContract.DETACHED_WINDOWS : "minds:detached-windows";
// Embedder -> workspace: what the chrome can do, right after WORKSPACE_READY. Payload: { canPopOut,
// opensExternalLinks?, opensCustomSchemeLinks?, opensLocalFiles?, immersive?, opensWorkspaceSettings?,
// showsCoachMarks?, declinesProviderRelay?, locatesChromeAnchors?, opensHelp?, grantsMicrophoneOnRequest?,
// drawsContextMenus? }: whether it takes OPEN_EXTERNAL, custom-scheme links there, OPEN_LOCAL_FILES, IMMERSIVE_REQUEST,
// and OPEN_WORKSPACE_SETTINGS, whether it draws a coach mark an OPEN_SHARE_SETTINGS asks for, whether it relays no
// provider sign-in (contract v20), so that none is asked of it, whether it answers LOCATE_CHROME_ANCHOR (contract v21),
// (opensHelp, from contract v22) whether it takes OPEN_HELP with its bug report, so a failure's "Report a bug" can work
// (absent, the workspace offers no such button), whether it held the microphone back from this frame and takes
// REQUEST_MICROPHONE (contract v24), which a page's shell connection sends when the frame refuses its request for the
// microphone (``app_contract.ts``), and whether a native menu shows for the right-clicks a page leaves alone (contract
// v25; the desktop app draws one, and a browser around a web chrome draws its own).
export const EMBEDDER_CAPABILITIES: "minds:embedder-capabilities" =
  "EMBEDDER_CAPABILITIES" in embedContract ? embedContract.EMBEDDER_CAPABILITIES : "minds:embedder-capabilities";
// Embedder -> workspace: return a pulled-out window to the desktop. Payload: { windowId, frame? }.
export const REATTACH_WINDOW: "minds:reattach-window" =
  "REATTACH_WINDOW" in embedContract ? embedContract.REATTACH_WINDOW : "minds:reattach-window";
// Embedder -> workspace: a step of a watched drag: the cursor left the chrome's window and its own
// desktop window follows it, came back inside, or was released out there.
// Payload: { windowId, phase: "out" | "in" | "released" }.
export const TEAR_OUT: "minds:tear-out" = "TEAR_OUT" in embedContract ? embedContract.TEAR_OUT : "minds:tear-out";
// The provider sign-in pair (contract v7), probed the same way.
// Workspace -> embedder: relay a provider sign-in's loopback callback into this workspace's flow and
// open its page. Payload: { url, flowId }.
export const PROVIDER_SIGN_IN: "minds:provider-sign-in" =
  "PROVIDER_SIGN_IN" in embedContract ? embedContract.PROVIDER_SIGN_IN : "minds:provider-sign-in";
// Embedder -> workspace: whether the chrome is relaying that sign-in. Payload: { relay }.
export const PROVIDER_SIGN_IN_ACK: "minds:provider-sign-in-ack" =
  "PROVIDER_SIGN_IN_ACK" in embedContract ? embedContract.PROVIDER_SIGN_IN_ACK : "minds:provider-sign-in-ack";
// Workspace -> embedder: that sign-in has ended, so the chrome can stop relaying it. Payload: { flowId }.
export const PROVIDER_SIGN_IN_END: "minds:provider-sign-in-end" =
  "PROVIDER_SIGN_IN_END" in embedContract ? embedContract.PROVIDER_SIGN_IN_END : "minds:provider-sign-in-end";
// Embedder -> workspace (contract v8, the workspace link routing plan): a popup (or an external page replacing a
// frame) a page of this workspace asked for, which Imbue Studio turned away from a window of its own; the workspace
// opens it where it belongs. Payload: { url }. Sent only to a workspace that announced ``opensLinks`` with
// WORKSPACE_READY, and a custom-scheme URL (contract v10) only to one that announced ``opensCustomSchemeLinks`` too.
export const OPEN_LINK: "minds:open-link" = "OPEN_LINK" in embedContract ? embedContract.OPEN_LINK : "minds:open-link";
// Workspace -> embedder (contract v8): open an external web, mailto, tel or (contract v10) custom-scheme link outside
// the workspace, which no app of it takes. Payload: { url }. Sent only to an embedder that said ``opensExternalLinks``
// with EMBEDDER_CAPABILITIES (and, for a custom-scheme link, ``opensCustomSchemeLinks``), or for an external link that
// embedder handed over with OPEN_LINK.
export const OPEN_EXTERNAL: "minds:open-external" =
  "OPEN_EXTERNAL" in embedContract ? embedContract.OPEN_EXTERNAL : "minds:open-external";
// Workspace -> embedder: ring one of the Imbue Studio chrome's own controls while the
// workspace's tour talks about it, or clear the ring. Payload: { anchor }, one of the
// chrome's anchor names ("share", "help", ...) or null. Fire-and-forget; a chrome that does
// not know the type ignores it, and the tour's words never depend on the ring.
export const HIGHLIGHT_CHROME: "minds:highlight-chrome" =
  "HIGHLIGHT_CHROME" in embedContract ? embedContract.HIGHLIGHT_CHROME : "minds:highlight-chrome";
// Workspace -> embedder (contract v21): ask where one of the chrome's own controls is drawn, so that a tour card about
// it can stand under it. Payload: { anchor }. Sent only to an embedder that said ``locatesChromeAnchors`` with
// EMBEDDER_CAPABILITIES.
export const LOCATE_CHROME_ANCHOR: "minds:locate-chrome-anchor" =
  "LOCATE_CHROME_ANCHOR" in embedContract ? embedContract.LOCATE_CHROME_ANCHOR : "minds:locate-chrome-anchor";
// Embedder -> workspace (contract v21): where the control a LOCATE_CHROME_ANCHOR asked about is drawn. Payload:
// { anchor, box }, the box in CSS px of this page's viewport (the chrome's bar is above it, so its top is negative),
// or null when the chrome does not show the control.
export const CHROME_ANCHOR_BOX: "minds:chrome-anchor-box" =
  "CHROME_ANCHOR_BOX" in embedContract ? embedContract.CHROME_ANCHOR_BOX : "minds:chrome-anchor-box";
// Whether the vendored contract lets CHROME_ANCHOR_BOX through: an older one drops it before any handler sees it, so
// the shell asks nothing it could not hear the answer to.
export const IS_CHROME_ANCHOR_BOX_DELIVERED: boolean = "CHROME_ANCHOR_BOX" in embedContract;

// Workspace -> embedder (contract v11): open the chrome's settings for the files shared from the user's computer
// (its Permissions pane, at Local files). Payload: {}. Sent only to an embedder that said ``opensLocalFiles`` with
// EMBEDDER_CAPABILITIES.
export const OPEN_LOCAL_FILES: "minds:open-local-files" =
  "OPEN_LOCAL_FILES" in embedContract ? embedContract.OPEN_LOCAL_FILES : "minds:open-local-files";
// Workspace -> embedder (contract v18): open the chrome's workspace settings at one of their groups. Payload:
// { group? }, a group's name ("suggestions"); absent, or one the chrome does not know, opens General. Sent only to
// an embedder that said ``opensWorkspaceSettings`` with EMBEDDER_CAPABILITIES.
export const OPEN_WORKSPACE_SETTINGS: "minds:open-workspace-settings" =
  "OPEN_WORKSPACE_SETTINGS" in embedContract ? embedContract.OPEN_WORKSPACE_SETTINGS : "minds:open-workspace-settings";

// The immersive-mode pair (contract v12, the Screen integration spec section 5), probed the same way.
// Workspace -> embedder: take the app window Fullscreen-API fullscreen with the keyboard locked for this window
// (``on: true``), or give it back. Payload: { windowId, on }. Sent only to an embedder that said ``immersive`` with
// EMBEDDER_CAPABILITIES, and from a user gesture when entering.
export const IMMERSIVE_REQUEST: "minds:immersive-request" =
  "IMMERSIVE_REQUEST" in embedContract ? embedContract.IMMERSIVE_REQUEST : "minds:immersive-request";
// Embedder -> workspace: immersive mode is now on or off, by a request or on the chrome's own (the user held
// Escape, the OS left fullscreen). Payload: { on, keyboardLocked, error? }.
export const IMMERSIVE_CHANGED: "minds:immersive-changed" =
  "IMMERSIVE_CHANGED" in embedContract ? embedContract.IMMERSIVE_CHANGED : "minds:immersive-changed";

// Workspace -> embedder: whether the chrome's title bar is wanted on screen (contract v25), probed the same way.
// Payload: { isWanted }. The shell's phone layout says ``false`` while a window fills the screen. A chrome from
// before v25 ignores the type, and keeps its bar.
const TITLEBAR_WANTED: "minds:titlebar-wanted" =
  "TITLEBAR_WANTED" in embedContract ? embedContract.TITLEBAR_WANTED : "minds:titlebar-wanted";

// The longest ``errorDetails`` (the failure a "Report a bug" is about) OPEN_HELP takes from contract v22; an
// embedder drops a message whose details run longer.
export const MAX_HELP_ERROR_DETAILS_LENGTH: number =
  "MAX_HELP_ERROR_DETAILS_LENGTH" in embedContract ? embedContract.MAX_HELP_ERROR_DETAILS_LENGTH : 16384;

type EmbedderMessageHandler = (message: ContractMessage) => void;

// Every embedder->workspace type the contract defines: the endpoint dispatches
// only the types it is handed a handler for, and each of these reaches its own
// handler and then the observer. A type outside this list the endpoint drops
// (the contract's tolerant policy), so an app message the chrome posts beside
// the contract's own (a notification's destination, `minds:show-routine`, say)
// never reaches the observer: the shell's relay.ts hands those on itself.
const EMBEDDER_TO_WORKSPACE_TYPES: readonly string[] = [
  CLOSE_ACTIVE_TAB,
  OPEN_AI_KEYS_ACK,
  PERMISSION_RESOLUTIONS,
  FOCUS_CHAT,
  EMBEDDER_CAPABILITIES,
  REATTACH_WINDOW,
  TEAR_OUT,
  PROVIDER_SIGN_IN_ACK,
  OPEN_LINK,
  IMMERSIVE_CHANGED,
  WORKSPACE_COLOR,
  CHROME_ANCHOR_BOX,
];

// One replaceable handler per embedder->workspace type, registered by the
// feature that owns it.
const handlerByType: Partial<Record<string, EmbedderMessageHandler>> = {};

// One replaceable observer of every embedder->workspace message, whatever its
// type: the shell's relay to the apps registered for it.
let messageObserver: EmbedderMessageHandler | null = null;

function dispatchEmbedderMessage(message: ContractMessage): void {
  handlerByType[message.type]?.(message);
  messageObserver?.(message);
}

// Created on first use rather than at import time so importing this module
// never touches `window` (unit tests run under node and stub it per test).
let endpoint: ContractEndpoint | null = null;

// A do-nothing endpoint for non-browser contexts: component unit tests run
// under node without a `window`, and features send/subscribe unconditionally.
const NULL_ENDPOINT: ContractEndpoint = {
  send: () => undefined,
  dispose: () => undefined,
};

function getEndpoint(): ContractEndpoint {
  if (endpoint === null) {
    if (typeof window === "undefined") return NULL_ENDPOINT;
    endpoint = createWorkspaceEndpoint({
      handlers: Object.fromEntries(EMBEDDER_TO_WORKSPACE_TYPES.map((type) => [type, dispatchEmbedderMessage])),
    });
  }
  return endpoint;
}

/** Send a workspace->embedder contract message (no-op when not embedded). */
export function sendToEmbedder(type: string, payload?: Record<string, unknown>): void {
  getEndpoint().send(type, payload);
}

/** Register the handler for one embedder->workspace type (replaces any prior one). */
export function setEmbedderMessageHandler(type: string, handler: EmbedderMessageHandler): void {
  getEndpoint();
  handlerByType[type] = handler;
}

/** Observe every embedder->workspace message of a type the contract defines,
 * after its type's own handler (replaces any prior observer). */
export function setEmbedderMessageObserver(observer: EmbedderMessageHandler): void {
  getEndpoint();
  messageObserver = observer;
}

/** Whether `type` is an embedder->workspace type the contract defines, which the
 * endpoint dispatches (and the observer sees); any other type from the chrome
 * the endpoint drops. */
export function isContractEmbedderMessageType(type: string): boolean {
  return EMBEDDER_TO_WORKSPACE_TYPES.includes(type);
}

/** What a page says it handles when it announces itself ready. */
export interface ReadyAnnouncement {
  /** Whether it opens the links Imbue Studio hands it with OPEN_LINK. */
  readonly opensLinks: boolean;
  /** Whether it takes custom-scheme links (``slack:``, ``vscode:``) among them. */
  readonly opensCustomSchemeLinks: boolean;
  /** Whether a chat of this workspace reports itself with CHAT_ON_SCREEN once it is drawn. */
  readonly reportsChatOnScreen: boolean;
  /** Whether the chat list reports its provider chooser with PROVIDER_CHOOSER_ON_SCREEN once it is drawn (and so
   * opens it on a workspace with nothing signed in before any chat exists). */
  readonly reportsProviderChooserOnScreen: boolean;
}

/** Tell the embedder this page is listening, so it can send what it held, and what it handles.
 * Called once per load, after the handlers that the held messages need. */
export function announceReadyToEmbedder(announcement: ReadyAnnouncement): void {
  sendToEmbedder(WORKSPACE_READY, {
    opensLinks: announcement.opensLinks,
    opensCustomSchemeLinks: announcement.opensCustomSchemeLinks,
    reportsChatOnScreen: announcement.reportsChatOnScreen,
    reportsProviderChooserOnScreen: announcement.reportsProviderChooserOnScreen,
  });
}

/** Tell the embedder this chat's transcript is drawn in a window the user can see. */
export function reportChatOnScreen(chatId: string): void {
  sendToEmbedder(CHAT_ON_SCREEN, { chatId });
}

/** Tell the embedder whether its title bar is wanted on screen. */
export function reportTitlebarWanted(isWanted: boolean): void {
  sendToEmbedder(TITLEBAR_WANTED, { isWanted });
}

/** Tell the embedder the chat list's provider chooser is drawn in a window the user can see. */
export function reportProviderChooserOnScreen(): void {
  sendToEmbedder(PROVIDER_CHOOSER_ON_SCREEN, {});
}

/** Clear the handler for one embedder->workspace type. */
export function clearEmbedderMessageHandler(type: string): void {
  delete handlerByType[type];
}

/** Tear the endpoint down so the next use rebinds to the current `window`. Test-only. */
export function resetEmbedEndpointForTesting(): void {
  if (endpoint !== null) {
    endpoint.dispose();
    endpoint = null;
  }
  for (const type of Object.keys(handlerByType)) delete handlerByType[type];
  messageObserver = null;
}
