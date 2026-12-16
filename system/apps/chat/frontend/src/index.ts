/**
 * The chat document: one page per chat (or per subagent view), served by the chat app at
 * `/<chat-id>` and framed by the workspace shell.
 */

import m from "mithril";
import "./style.css";
import { getChatAgentId, getChatId, getChatSessionId } from "./document-meta";
import { addActiveAgentChangedListener, addMentionsUpdatedListener, getChatById, initChats } from "./models/Chats";
import { forgetPendingChoice } from "./models/ModelSettings";
import { trackPendingLaneSettlement } from "./models/PendingLane";
import { ensureParticipants } from "./models/Participants";
import {
  closeProviderChooser,
  followFirstRunProviderStepElsewhere,
  isProviderChooserOpen,
  loadAccountsWithRetry,
} from "./models/Providers";
import { getShellConnection } from "./shellConnection";
import { ChatToasts } from "./chatToasts";
import { ProviderChooserModal } from "./views/ProviderChooserModal";
import { llmApi } from "./llm-api";
import type { LlmApi } from "./llm-api";
import { runHook } from "./hooks";
import { trackBackendArrivals } from "./models/OutgoingMessages";
import { countSentTurnsSince, isMessageCarriedBySwitch } from "./models/Response";
import { ChatPanel } from "./views/ChatPanel";
import { watchMotionPreference } from "./views/first-run-welcome";
import { SubagentView } from "./views/SubagentView";
import { initShellPermissionResolutions } from "./views/permission-card";
import { showLoungeComposerHintOnce } from "./views/LoungeHint";
import { connectChatToShell, getShellHandshake, isFrameRendered, isPageShown } from "./shell";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { installCursorHidingWhileTyping } from "@imbue/workspace-ui/src/hideCursorWhileTyping";
import { createContextMenuOpener } from "@imbue/workspace-ui/src/components/contextMenuOpener";
import { prependToComposer } from "./views/MessageInput";
import { COMPACT_MEDIA_QUERY, isCompactLayout } from "./compactLayout";

declare global {
  interface Window {
    $llm: LlmApi;
  }
  var $llm: LlmApi;
}

window.$llm = llmApi;

/** The page's one component: the chat (or the subagent view), plus the modals a chat can raise. */
function ChatDocument(chatId: string, agentId: string, sessionId: string): m.Component {
  // The Lounge's one-time hint points at the composer, which only the chat's own page has.
  const afterDraw = (): void => {
    if (sessionId === "") showLoungeComposerHintOnce(getChatById(chatId), isPageShown());
  };
  return {
    oncreate: afterDraw,
    onupdate: afterDraw,
    view() {
      // The page is the whole frame: the shell sizes the frame to its pane, and everything
      // below (the transcript's scroll container, the composer) is laid out from this height.
      return m("div", { class: "chat-document flex flex-col", style: "height: 100svh" }, [
        sessionId === ""
          ? m(ChatPanel, { chatId, isVisible: isFrameRendered(), isCompact: isCompactLayout() })
          : m(SubagentView, { chatId, agentId, subagentSessionId: sessionId }),
        // The provider chooser: a chat with no provider to start on opens it from its composer, and
        // the model bar's "+ Add a provider" and a provider-fault notice open it too.
        isProviderChooserOpen() ? m(ProviderChooserModal, { onDismiss: closeProviderChooser }) : null,
        m(ChatToasts, { connection: getShellConnection() }),
      ]);
    },
  };
}

async function bootstrap(): Promise<void> {
  const chatId = getChatId();
  const agentId = getChatAgentId();
  const sessionId = getChatSessionId();
  // The chat app's own WebSocket, read for this page's own chat.
  initChats();
  trackBackendArrivals(isMessageCarriedBySwitch, countSentTurnsSince);
  trackPendingLaneSettlement();
  // A chat that moved to a new agent starts on that harness's own model (spec 5.12): an
  // optimistic pick made for the old agent would otherwise sit on the bar until its timeout.
  addActiveAgentChangedListener((chatId) => forgetPendingChoice(chatId));
  initShellPermissionResolutions();
  const isChatPage = sessionId === "";
  // Only the chat's own page reports the chat's presence: a subagent view on screen is not the
  // chat being read.
  const connection = connectChatToShell(chatId, {
    isPresenceReported: isChatPage,
    path: isChatPage ? `/${chatId}` : `/${chatId}.${agentId}.${sessionId}`,
  });
  // The element menu (element-reference-menu plan section 7.3): a chat page drafts a reference straight into its
  // own composer (which attaches it as a file), whoever frames it; a sub-agent view has no composer and asks the
  // shell, through the root.
  installElementContextMenu({
    connection,
    handshake: getShellHandshake,
    draft: isChatPage ? (text) => prependToComposer(chatId, text) : undefined,
    isDraftAvailable: isChatPage ? () => true : undefined,
    open: createContextMenuOpener().open,
  });
  // The pointer hides while text is typed into the composer.
  installCursorHidingWhileTyping(document);
  void loadAccountsWithRetry();
  // The first-run welcome waits on the provider page, which comes down on the word of the frame it was left in.
  followFirstRunProviderStepElsewhere();
  // Who this page is and who everyone else is, so a turn is drawn as the viewer's own or as another person's;
  // read again when someone's mentions change, which is the one push that follows a sender joining.
  void ensureParticipants();
  addMentionsUpdatedListener(() => void ensureParticipants());
  // A page visited directly follows its own width into and out of the phone layout; a framed one is told.
  window.matchMedia(COMPACT_MEDIA_QUERY).addEventListener("change", () => m.redraw());
  // The first-run chat's welcome ends when reduced motion is turned on while it plays.
  watchMotionPreference();
  const rootElement = document.getElementById("app");
  if (rootElement) {
    m.mount(rootElement, ChatDocument(chatId, agentId, sessionId));
    await runHook("ready");
  }
}

window.addEventListener("load", bootstrap);
