/**
 * The chat page's side of the workspace shell: the contract connection, and the two things a
 * chat page asks the shell for -- a sibling chat, and a subagent view -- both through the path
 * form of `shell:open` (desktop-interface contracts.md section 7), since the page lives in its
 * own document. A sibling chat is asked for at the chat root's path for it, so the shell opens a
 * root window showing it (the root that frames this page intercepts the request and selects the
 * chat in place instead, see root/relay.ts).
 */

import m from "mithril";
import { adoptClientIdentity, getClientId } from "@imbue/workspace-ui/src/models/ClientIdentity";
import { addChatsUpdatedListener, createChat, getChatById } from "./models/Chats";
import { refreshKeybindings } from "./models/keybindings";
import type { CreatedChat } from "./models/Chats";
import type { ModelIdentity } from "./models/ModelSettings";
import { ensureParticipants } from "./models/Participants";
import { noteProviderRelayDeclined } from "./models/providerRelay";
import { noteMicrophoneGrantedOnRequest } from "./models/microphoneRequest";
import { rereadNextStepSuggestions } from "./models/Suggestions";
import {
  EMBEDDER_CAPABILITIES,
  OPEN_SHARE_SETTINGS,
  OPEN_WORKSPACE_SETTINGS,
  reportChatOnScreen,
  reportProviderChooserOnScreen,
  sendToEmbedder,
  setEmbedderMessageHandler,
} from "@imbue/workspace-ui/src/embed";
import { connectToShell } from "@imbue/workspace-ui/src/app_contract";
import type { PageBox, ShellConnection, ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import type { ShareSettingsCoachMark } from "@imbue/workspace-ui/src/embed";
import { getShellConnection, setShellConnection } from "./shellConnection";
import {
  currentPresenceState,
  reportFocusChange,
  reportInput,
  reportPresence,
  startPresenceReporting,
} from "./presence";
import type { ChatPageEmbedApi } from "./embedApi";
import { setCompactFromRoot } from "./compactLayout";
import { rootPathFor } from "./root/selection";
import { uploadFilesToComposer } from "./models/ComposerAttachments";
import {
  focusComposerUnasked,
  prependToComposer,
  raiseFailureNotice,
  setComposerHint,
  stopDictationWhenHidden,
} from "./views/MessageInput";
import { mirrorParentTheme, wearThemeFromMessage } from "@imbue/workspace-ui/src/themes/themeClient";

/** The path of a sub-agent view: the chat, the agent whose session it is, and the session. */
export function subagentViewPath(key: string): string {
  return `/${key}`;
}

let lastHandshake: ShellHandshake | null = null;

/** The shell's last handshake to this page (or the root's, handed down), null before one. */
export function getShellHandshake(): ShellHandshake | null {
  return lastHandshake;
}

// Whether the Imbue Studio chrome said it opens its workspace settings when a page asks: read off the handshake by
// a page greeted after the chrome spoke, and off the chrome's own word, which the shell passes on, by one already
// open. A page the chat root frames hears only the handshake, which the root keeps up to date.
let isWorkspaceSettingsOpenedByChrome = false;

/** Whether a chrome stands above this page that opens its workspace settings when asked. */
export function opensWorkspaceSettings(): boolean {
  return isWorkspaceSettingsOpenedByChrome;
}

/** Ask the Imbue Studio chrome to open its workspace settings at ``group``. */
export function openWorkspaceSettings(group: string): void {
  sendToEmbedder(OPEN_WORKSPACE_SETTINGS, { group });
}

// Whether the chrome said it draws coach marks on its own controls, read the same two ways.
let isCoachMarkDrawnByChrome = false;

/** Whether a chrome stands above this page that draws coach marks on its own controls when asked. */
export function showsCoachMarks(): boolean {
  return isCoachMarkDrawnByChrome;
}

/** Ask the Imbue Studio chrome to open its share settings on the whole workspace, with a coach mark at
 *  ``coachMark``. */
export function openShareSettingsWithCoachMark(coachMark: ShareSettingsCoachMark): void {
  sendToEmbedder(OPEN_SHARE_SETTINGS, { coachMark });
}

// What this page last told the shell of its chat's agent. No to begin with, which is what a shell that has not heard
// from a page takes it to say.
let isAgentWorkingReported = false;

/**
 * After a look at this page's chat: tell the shell whether a reply is under way in it, when that has changed since
 * the shell was last told. The shell begins its show-around tour when an agent goes to work, and puts the
 * onboarding checklist up once one has worked a while, and a chat page knows a turn's start and end on every harness.
 */
export function reportAgentWorking(isWorking: boolean): void {
  if (isWorking === isAgentWorkingReported) return;
  isAgentWorkingReported = isWorking;
  getShellConnection()?.agentWorking(isWorking);
}

// What this page last told the shell of holding the workspace's avatar out of sight; null until it has said anything.
let isAvatarHoldReported: boolean | null = null;

/** Tell the shell whether this page holds the workspace's avatar out of sight, drawing the agent's character itself
 *  (the first-run welcome): the first time, whatever it says, and after that when it has changed. */
export function reportAvatarHold(isHeld: boolean): void {
  // A framed page counts as off screen until it is told shown, by the shell or the chat root framing it, so a first no
  // before then could be wrong, and would show the avatar for a moment to a shell that keeps it unseen until a page's
  // first word.
  if (isAvatarHoldReported === null && !isHeld && !isShownKnown) return;
  if (isHeld === isAvatarHoldReported) return;
  isAvatarHoldReported = isHeld;
  getShellConnection()?.avatarHold(isHeld);
}

/** How long the page waits for the shell's answer to a flight before it takes no answer for a no: a shell that does
 *  not know the message never answers. */
const AVATAR_FLIGHT_ANSWER_WAIT_MS = 1000;

// The answer the page is waiting for to its last flight; null while it waits for none.
let takeAvatarFlightAnswer: ((isTaken: boolean) => void) | null = null;

/**
 * Ask the shell to fly the agent's character this page draws in ``box`` into the workspace's avatar, and tell
 * ``onAnswer`` whether it took the flight: no at once where no shell frames the page, and no when none answers in
 * time. An answer that comes after that is dropped.
 */
export function askAvatarFlight(box: PageBox, onAnswer: (isTaken: boolean) => void): void {
  const connection = getShellConnection();
  if (connection === null || !connection.hasShell()) {
    onAnswer(false);
    return;
  }
  const take = (isTaken: boolean): void => {
    clearTimeout(timer);
    if (takeAvatarFlightAnswer === take) takeAvatarFlightAnswer = null;
    onAnswer(isTaken);
  };
  const timer = setTimeout(() => take(false), AVATAR_FLIGHT_ANSWER_WAIT_MS);
  takeAvatarFlightAnswer = take;
  connection.avatarFlight(box);
}

// Whether the shell says this page is on screen: true until told otherwise on a top-level
// visit, and false from the moment a framed page connects, until the shell says shown.
let isShown = true;
// Whether the page knows if it is on screen: at once on a top-level visit, and for a framed page once it has been told
// shown or hidden, by the shell or the chat root framing it.
let isShownKnown = true;

/** Whether this page is on screen, as the shell or the chat root framing it last said. */
export function isPageShown(): boolean {
  return isShown;
}

/**
 * Whether the frame's document is laid out at all: what the transcript's scroll management
 * keys on. A frame hidden with `display: none` (the chat root's held frames) drops the
 * document's layout in the same pass that the page's scroll container starts reporting zero
 * sizes (the frame's viewport, `innerHeight`, keeps its old value); the shell keeps a hidden
 * window's page laid out at its size, and its `shell:shown` and `shell:hidden` feed presence.
 * Reading the layout keeps the panel's visibility in lockstep with the element, so a redraw
 * while hidden (a streamed event) never runs the scroll management against a zero-height
 * element.
 */
export function isFrameRendered(): boolean {
  return document.documentElement.getBoundingClientRect().height > 0;
}

/** Whether the shell shows this page and the page's frame is laid out. */
function isShownAndRendered(): boolean {
  return isShown && isFrameRendered();
}

/**
 * Whether somebody can be looking at this page: shown and laid out, and, where no shell frames the page to say
 * when it is shown, in a visible document.
 */
export function isChatOnScreen(): boolean {
  return isShownAndRendered() && (getShellConnection()?.isFramed === true || document.visibilityState === "visible");
}

let isChatOnScreenReported = false;

/**
 * After a draw of this chat's transcript: tell the Imbue Studio chrome, once per page, that the chat is on screen.
 * The chrome keeps its wash over a new workspace until the welcome chat says this, so a transcript still loading or a
 * page the shell has not shown yet does not count.
 */
export function reportChatOnScreenOnce(chatId: string, isTranscriptLoaded: boolean): void {
  if (isChatOnScreenReported || !isTranscriptLoaded || !isShownAndRendered()) return;
  isChatOnScreenReported = true;
  reportChatOnScreen(chatId);
}

let isProviderChooserOnScreenReported = false;

/**
 * After a draw of the chat root's provider chooser: tell the Imbue Studio chrome, once per page, that the chooser is
 * on screen. ``isShownByShell`` is the root's own shown state (the root, not a chat page, owns this chooser). The
 * chrome lifts its wash over a new workspace on this as it does on the welcome chat's report, so a root the shell
 * has not shown yet does not count.
 */
export function reportProviderChooserOnScreenOnce(isShownByShell: boolean): void {
  if (isProviderChooserOnScreenReported || !isShownByShell || !isFrameRendered()) return;
  isProviderChooserOnScreenReported = true;
  reportProviderChooserOnScreen();
}

export interface ChatShellOptions {
  /**
   * Whether this page reports its presence for `chatId`. A chat's own page does; a subagent
   * view does not: it is not the chat, so its being on screen says nothing about whether the
   * user is reading the chat.
   */
  isPresenceReported: boolean;
  /** The path this page is served at, which it reports as its location (contracts.md section 7). */
  path: string;
}

/**
 * Connect the page for `chatId`: adopt the client identity the shell hands over, follow the
 * window's visibility for the panel and (when this page reports it) for presence, forward
 * focus so the shell raises the window, and (when this page reports presence) report the
 * document's focus as it comes and goes and a person's input in the page, framed or visited directly.
 */
export function connectChatToShell(chatId: string, options: ChatShellOptions): ShellConnection {
  const { isPresenceReported } = options;
  const onHandshake = (received: ShellHandshake): void => {
    lastHandshake = received;
    isWorkspaceSettingsOpenedByChrome = received.opensWorkspaceSettings;
    isCoachMarkDrawnByChrome = received.showsCoachMarks;
    noteProviderRelayDeclined(received.declinesProviderRelay);
    noteMicrophoneGrantedOnRequest(received.grantsMicrophoneOnRequest);
    adoptClientIdentity({ clientId: received.clientId, desktopId: received.desktopId });
    // Hidden until the shell says shown: a page can load into a background tab, and open
    // (any page's unexpired visible or hidden report) is what a hidden report keeps.
    if (isPresenceReported) startPresenceReporting(chatId, received.clientId, isShown ? "visible" : "hidden");
    // A shell forgets what a page said when the page's frame loads, which can be after the page spoke, and greets
    // it then.
    if (isAgentWorkingReported) connection?.agentWorking(true);
    if (isAvatarHoldReported !== null) connection?.avatarHold(isAvatarHoldReported);
    m.redraw();
  };
  const onShown = (): void => {
    isShown = true;
    isShownKnown = true;
    if (isPresenceReported) reportPresence("visible");
    // Whoever joined while the page was out of view is drawn right once it is back, and so is a reply that ended
    // meanwhile, with its suggestions.
    void ensureParticipants();
    rereadNextStepSuggestions(chatId);
    m.redraw();
  };
  const onHidden = (): void => {
    isShown = false;
    isShownKnown = true;
    if (isPresenceReported) reportPresence("hidden");
    // A page out of view stops dictating and keeps its words (the workspace-voice-input spec, D5).
    stopDictationWhenHidden();
    m.redraw();
  };
  // A chat page wears its desktop's theme: told by the shell when it frames the page itself, read off the chat
  // root when the root frames it (the shell never messages those).
  const connection = connectToShell({
    onHandshake,
    onShown,
    onHidden,
    onTheme: (theme, revision, isPreview, workspaceColor) =>
      void wearThemeFromMessage({ theme, revision, isPreview, workspaceColor }),
    onKeybindingsChanged: () => void refreshKeybindings(),
    onAvatarFlightTaken: (isTaken) => takeAvatarFlightAnswer?.(isTaken),
  });
  setShellConnection(connection);
  void refreshKeybindings();
  mirrorParentTheme();
  setEmbedderMessageHandler(EMBEDDER_CAPABILITIES, (message) => {
    isWorkspaceSettingsOpenedByChrome = message.opensWorkspaceSettings === true;
    isCoachMarkDrawnByChrome = message.showsCoachMarks === true;
    noteProviderRelayDeclined(message.declinesProviderRelay === true);
    noteMicrophoneGrantedOnRequest(message.grantsMicrophoneOnRequest === true);
    m.redraw();
  });
  if (connection.isFramed) {
    // The chat root frames chat pages from this same origin and drives them by calling in
    // rather than by messaging (of the shell's messages, only the handshake and the answers its
    // relay passes down, ``shell:keybindings-changed`` and ``shell:avatar-flight-taken``, come down
    // as messages: ``root/relay.ts``); the shell's own frames ignore this, since a cross-origin
    // parent cannot reach it.
    const embedApi: ChatPageEmbedApi = {
      shown: onShown,
      hidden: onHidden,
      prependDraft: (text) => prependToComposer(chatId, text),
      tellFailure: (failure) => raiseFailureNotice(chatId, { describe: () => failure, error: null }),
      hintComposer: (hint) => setComposerHint(chatId, hint),
      attachFiles: (files) => uploadFilesToComposer(chatId, files),
      setCompact: (isCompact) => {
        setCompactFromRoot(isCompact);
        m.redraw();
      },
      focus: () => {
        if (!focusComposerUnasked()) window.focus();
      },
    };
    window.chatPageEmbed = embedApi;
  }
  if (!connection.isFramed) {
    // A direct visit has no shell to say when the page is showing; the document's own
    // visibility is the closest fact, and there is no shell-handed client id to report.
    if (isPresenceReported) {
      startPresenceReporting(chatId, "direct-visit", document.visibilityState === "visible" ? "visible" : "hidden");
    }
    document.addEventListener("visibilitychange", () => {
      const isVisible = document.visibilityState === "visible";
      if (isPresenceReported) {
        reportPresence(isVisible ? "visible" : "hidden");
        if (isVisible) rereadNextStepSuggestions(chatId);
      }
      // What waits for the page to be on screen (``isChatOnScreen``) is drawn as that changes.
      m.redraw();
    });
  } else {
    isShown = false;
    isShownKnown = false;
  }
  if (isPresenceReported) {
    window.addEventListener("pagehide", () => {
      if (currentPresenceState() !== "closed") reportPresence("closed");
    });
    window.addEventListener("focus", reportFocusChange);
    window.addEventListener("blur", reportFocusChange);
    for (const type of ["pointerdown", "keydown"]) {
      window.addEventListener(type, reportInput, { capture: true, passive: true });
    }
  }
  window.addEventListener("focus", () => {
    connection?.focused();
    void ensureParticipants();
  });
  reportChatLocation(chatId, options.path);
  return connection;
}

/** Report where this page is and what it is called, now and whenever the chat's title changes.
 *
 * A chat's own page is titled after the chat; a sub-agent view reports no title, so the shell
 * titles its window after the app. */
function reportChatLocation(chatId: string, path: string): void {
  let reportedTitle: string | null = null;
  const report = (): void => {
    const title = getChatById(chatId)?.title ?? "";
    if (title === reportedTitle) return;
    reportedTitle = title;
    if (title !== "") document.title = title;
    getShellConnection()?.location(path, title);
  };
  report();
  addChatsUpdatedListener(report);
}

/**
 * Open a new chat on `accountId` beside this one, with ``message`` as its first message when
 * given and ``pick`` as the model it runs on (null for the harness's default). The switch
 * dialog's "Start a new chat" calls this with the draft and the pick, and the failed-switch
 * notice with neither. The chat is filed in no project: the desktop has none. A person pressed a button for it,
 * so the create names the client it came from, as the New chat button's does. Rejects with the create's failure,
 * for the caller to tell.
 */
export async function startChatOnAccount(
  accountId: string,
  message: string = "",
  pick: ModelIdentity | null = null,
): Promise<void> {
  const created: CreatedChat = await createChat("", accountId, message, pick, getClientId());
  getShellConnection()?.openPath(rootPathFor(created.chatId), "focus");
  m.redraw();
}

/** Bring up the chat page of ``chatId``: a subagent view's way back to the chat it came from. */
export function openChatPage(chatId: string): void {
  getShellConnection()?.openPath(rootPathFor(chatId), "focus");
}

/**
 * Open the subagent view for `sessionId` of this page's chat beside it, by its path alone: the
 * view's key names the chat, the agent whose harness session it is (the chat's active agent,
 * else the chat's own id), and the session.
 */
export function openSubagentView(chatId: string, sessionId: string): void {
  const key = `${chatId}.${getChatById(chatId)?.active_agent.agent_id ?? chatId}.${sessionId}`;
  getShellConnection()?.openPath(subagentViewPath(key), "focus");
}
