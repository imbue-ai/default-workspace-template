/**
 * "Ask an agent to fix this" for a chat that cannot start. What stopped it may be the workspace itself (a full disk,
 * no memory left), which a new chat would meet too, so the task goes straight to a chat whose agent already exists,
 * through the chat app's own send route rather than through the shell. The shell never sees that ask, so a refused
 * one is told here, in a toast, as the shell tells one of its own.
 */

import { CHANGE_NOT_ANSWERED_SENTENCE, DRAFT_ASK_LABEL, assistRequest } from "@imbue/workspace-ui/src/app_contract";
import type { ShellConnection, StartOutcome } from "@imbue/workspace-ui/src/app_contract";
import { toastChatFailure } from "../chatToasts";
import type { HandOffOutcome } from "@imbue/workspace-ui/src/models/toasts";
import { describeRequestFailure } from "@imbue/workspace-ui/src/models/request-error";
import { getChatById, getChats, getMainChatId } from "../models/Chats";
import type { ProvisionalChat } from "../models/Chats";
import { mintMessageId, sendMessage } from "../models/Response";
import { openChatPage } from "../shell";
import { getShellConnection } from "../shellConnection";
import { joinDetailLines, plainFailureLinesOf, plainFailureSentence } from "./failure-lines";
import type { FailureLines } from "./failure-lines";

/** The chat an ask about ``failingChatId`` goes to: the main chat when it is an agent chat, else the agent chat
 *  messaged most recently, the failing chat never being either; null when no other agent chat exists. */
export function chatToAskAbout(failingChatId: string): string | null {
  const others = getChats().filter((chat) => chat.kind === "agent" && chat.chat_id !== failingChatId);
  const mainChatId = getMainChatId();
  if (others.some((chat) => chat.chat_id === mainChatId)) return mainChatId;
  const byRecency = [...others].sort((one, other) => (other.last_messaged_at ?? 0) - (one.last_messaged_at ?? 0));
  return byRecency[0]?.chat_id ?? null;
}

/** The chat an ask about ``provisional``'s failed create goes to (``chatToAskAbout``); null as well for a chat that
 *  names no account, whose way out is a sign-in, which an agent cannot make. */
export function chatToAskAboutFailedCreate(provisional: ProvisionalChat): string | null {
  return provisional.account_id === "" ? null : chatToAskAbout(provisional.chat_id);
}

// The kinds of refused send whose sentence speaks only of the asked chat's agent or of the workspace, so it reads
// right after "Couldn't ask <chat>.". The others speak of the message box a typed message came from, which an ask
// never sat in, so the ask words them itself and keeps the send's sentence behind See details.
const KINDS_WHOSE_SENTENCE_FITS_AN_ASK: ReadonlySet<string> = new Set([
  "input_blocked",
  "not_ready",
  "state_unknown",
  "agent_unreachable",
  "agent_not_found",
  "not_submitted",
  "agent_start_failed",
  "chat_starting",
  "agent_list_unreadable",
]);

/** What follows "Couldn't ask <chat>." for a refusal the send route worded as ``sentence``. */
function askedChatSentence(kind: string | null, sentence: string): string {
  if (kind !== null && KINDS_WHOSE_SENTENCE_FITS_AN_ASK.has(kind)) return sentence;
  return kind === "chat_gone" ? "It is no longer here." : "The request didn't reach it.";
}

/** An ask of ``targetChatId`` that was refused or got no answer. It is told beside another chat's failure, where the
 *  send route's sentence alone ("The agent is waiting on something in its terminal.") would read as being about that
 *  chat, so it leads with the chat that was asked, and its details are headed with that chat to tell them from the
 *  failure's own. */
function describeAskFailure(error: unknown, targetChatId: string): FailureLines {
  const title = getChatById(targetChatId)?.title;
  const asked = title === undefined ? "the other chat" : `"${title}"`;
  const askedAtStart = title === undefined ? "The other chat" : asked;
  const failure = describeRequestFailure(error, "change");
  const lead = `Couldn't ask ${asked}`;
  const lines: FailureLines =
    failure.cause === "user_facing"
      ? {
          body: [`${lead}.`, askedChatSentence(failure.kind, failure.userFacingMessage)],
          details: KINDS_WHOSE_SENTENCE_FITS_AN_ASK.has(failure.kind ?? "")
            ? failure.details
            : joinDetailLines([failure.userFacingMessage, failure.details]),
          isHelpOwed: !failure.isRoutine,
        }
      : // Its toast offers no Try again.
        plainFailureLinesOf(failure, lead, {
          notAnswered: `The workspace didn't answer. ${askedAtStart} may not have been asked.`,
          retry: "none",
        });
  return { ...lines, details: lines.details === null ? null : `Asking ${asked}:\n${lines.details}` };
}

async function sendAsk(targetChatId: string, request: string): Promise<StartOutcome> {
  try {
    await sendMessage(targetChatId, assistRequest(request), mintMessageId());
  } catch (error) {
    const lines = describeAskFailure(error, targetChatId);
    // A refusal that owes help offers the same request as a draft and, through the toasts, a bug report; one that
    // owes none (an agent waiting on its terminal) is only asked again.
    toastChatFailure(lines, {
      isAgentWithheld: true,
      actions: lines.isHelpOwed
        ? [
            {
              label: DRAFT_ASK_LABEL,
              // The toast goes once the draft is in a chat's box, and stays for its other buttons while it is not.
              run: () =>
                draftThroughShell(request).then((drafted): HandOffOutcome =>
                  drafted.isOpened ? "delivered" : "not-delivered",
                ),
              keepsToast: true,
            },
          ]
        : [],
    });
    return {
      isOpened: false,
      failure: { message: plainFailureSentence(lines), details: lines.details, isHelpOwed: lines.isHelpOwed },
    };
  }
  openChatPage(targetChatId);
  return { isOpened: true };
}

/** A refused ask's request left unsent in a chat's message box, which only the shell can do; it writes the assist
 *  command in front of the request itself. */
function draftThroughShell(text: string): Promise<StartOutcome> {
  const shell = getShellConnection();
  if (shell !== null) return shell.askAgent(text, "draft");
  return Promise.resolve({
    isOpened: false,
    failure: { message: CHANGE_NOT_ANSWERED_SENTENCE, details: null, isHelpOwed: false },
  });
}

/** What ``askAgentToFix`` and ``AskAgentToFixButton`` take in place of the page's shell connection, so the ask is a
 *  message to ``targetChatId``, shown once it is sent. It never passes through the shell, which writes the assist
 *  command for the asks that do, so it is put in front here for the agent to run the workspace's assist flow. A
 *  draft of a refused ask, and a bug report about one, still go to the shell. */
export function askConnectionToChat(
  targetChatId: string,
): Pick<ShellConnection, "hasShell" | "askAgent" | "canReportBug" | "reportBug"> {
  return {
    // The send route carries the ask, so it can be made with or without a shell framing the page.
    hasShell: () => true,
    askAgent: (text, delivery) => (delivery === "draft" ? draftThroughShell(text) : sendAsk(targetChatId, text)),
    canReportBug: () => getShellConnection()?.canReportBug() ?? false,
    reportBug: (failure) => getShellConnection()?.reportBug(failure),
  };
}
