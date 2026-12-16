/**
 * The chat root's relay for the chat page it nests: the one declared module of this frontend
 * that touches the message primitives (``test_embed_ratchets.py``).
 *
 * A chat page inside the root posts to ``window.parent`` exactly as it would to the shell.
 * Some of those messages are the shell's business and go up unchanged, as the shell's own relay
 * forwards the frames it created (desktop-interface contracts.md section 7): the ``minds:``
 * messages for the minds chrome, ``shell:focused`` (which the root re-posts as its own, since the
 * shell raises the root's window for it), ``shell:input`` (typing in a nested page is this client's
 * activity, which the shell's heartbeat reports), ``shell:open`` of a sub-agent view, ``shell:draft-text``
 * from a sub-agent view (which has no composer of its own to draft into), ``shell:message`` (for
 * whichever app registered its type), ``shell:open-link`` (a clicked link or script popup the
 * app contract hands on -- a local URL, another app's address, a ``file:`` URL, an external web,
 * ``mailto:`` or ``tel:`` link -- which the shell opens where it belongs), and a failure's
 * ``shell:ask-agent`` ("Ask an agent to fix this"), ``shell:start-with-text`` and ``shell:report-bug``.
 * A page's ``shell:avatar-flight`` (its first-run welcome's character, to fly into the workspace's
 * avatar) goes up too, its box put in the root's own viewport, since the box is in the page's and the
 * page is drawn somewhere in the root; one whose box the root cannot place is answered no at once.
 * One ``shell:open`` is the root's own business: a page asking for a sibling chat names the
 * root's path for it (``/?chat=<id>``), and the root that already frames a chat list selects
 * that chat in place, exactly as its own New chat button does, rather than asking the shell for
 * a second root window. A page's ``shell:agent-working`` (whether a reply is under way in its chat)
 * and ``shell:avatar-hold`` (whether it holds the workspace's avatar out of sight) stop here too,
 * and the root says its own: the shell hears every nested page as the root, one frame, so the root
 * keeps each page's last word (``pageReports.ts``) and tells the shell yes while any page it holds
 * says yes, when that changes and again when the shell greets the root while one does. A page
 * whose frame is destroyed or loads again takes its word with it. Everything else a page posts --
 * its capabilities, its location -- is the root's to know and stops here; the root reports its
 * own. A root opened on its own has no shell to forward to, and drops them.
 *
 * Two kinds go the other way. The shell's handshake to the root is handed to each inner page
 * (``handHandshakeDown``), so a page's app contract knows a shell stands above it; a page under a
 * root opened on its own gets none, and leaves its links to the browser. And the minds chrome
 * answers some of an inner page's asks, and its answer reaches the root, which the shell frames,
 * not the page that asked: those answers (``minds:provider-sign-in-ack``, and
 * ``minds:permission-resolutions``, the verdict on a permission request a page asked the chrome
 * to open, which the page's card flips on and whose activity strip covers the wait for the agent
 * to be told) are passed down to the root's inner frames, as are the shell's
 * ``shell:keybindings-changed`` (each inner page re-fetches its resolved chords), its
 * ``shell:ask-agent-result`` and ``shell:start-with-text-result`` (each inner page settles only a request it
 * sent, by its id), and ``shell:avatar-flight-taken`` (the answer to a page's flight, which only a page
 * waiting on one takes). Everything else the chrome sends is the root's own to handle.
 *
 * Trust: a message going up counts only when its source is one of the root's own inner frames,
 * and is forwarded only to ``window.parent``; a message going down counts only when its source is
 * ``window.parent``, and is forwarded only to the root's inner frames.
 */

import {
  SHELL_AGENT_WORKING,
  SHELL_ASK_AGENT,
  SHELL_ASK_AGENT_RESULT,
  SHELL_AVATAR_FLIGHT,
  SHELL_AVATAR_FLIGHT_TAKEN,
  SHELL_AVATAR_HOLD,
  SHELL_DRAFT_TEXT,
  SHELL_FOCUSED,
  SHELL_HANDSHAKE,
  SHELL_INPUT,
  SHELL_KEYBINDINGS_CHANGED,
  SHELL_MESSAGE,
  SHELL_OPEN,
  SHELL_OPEN_LINK,
  SHELL_REPORT_BUG,
  SHELL_START_WITH_TEXT,
  SHELL_START_WITH_TEXT_RESULT,
  boxInFramingViewport,
  pageBoxOf,
} from "@imbue/workspace-ui/src/app_contract";
import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { PERMISSION_RESOLUTIONS, PROVIDER_SIGN_IN_ACK } from "@imbue/workspace-ui/src/embed";
import { makePageReports } from "./pageReports";
import type { PageReports } from "./pageReports";
import { selectionFromSearch } from "./selection";

const MINDS_PREFIX = "minds:";
const FORWARDED_SHELL_TYPES: ReadonlySet<string> = new Set([
  SHELL_FOCUSED,
  SHELL_INPUT,
  SHELL_OPEN,
  SHELL_DRAFT_TEXT,
  SHELL_MESSAGE,
  SHELL_OPEN_LINK,
  SHELL_START_WITH_TEXT,
  SHELL_ASK_AGENT,
  SHELL_REPORT_BUG,
]);
const FORWARDED_TO_INNER_TYPES: ReadonlySet<string> = new Set([
  PROVIDER_SIGN_IN_ACK,
  PERMISSION_RESOLUTIONS,
  SHELL_KEYBINDINGS_CHANGED,
  SHELL_ASK_AGENT_RESULT,
  SHELL_START_WITH_TEXT_RESULT,
  SHELL_AVATAR_FLIGHT_TAKEN,
]);

/** The yes-or-no reports of a page's that the root keeps per page and answers with its own word for all its pages:
 *  each message's type, and the field that carries the page's word. */
const KEPT_REPORTS: readonly { readonly type: string; readonly field: string }[] = [
  { type: SHELL_AGENT_WORKING, field: "isWorking" },
  { type: SHELL_AVATAR_HOLD, field: "isHeld" },
];

/** Whether a posted message is one the root passes up to the shell. */
export function isForwardedToShell(data: unknown): boolean {
  if (data === null || typeof data !== "object") return false;
  const type = (data as { type?: unknown }).type;
  if (typeof type !== "string") return false;
  return type.startsWith(MINDS_PREFIX) || FORWARDED_SHELL_TYPES.has(type);
}

/** Whether a message from the parent is one of the chrome's answers to an inner page, which the root passes down. */
export function isForwardedToInnerFrames(data: unknown): boolean {
  if (data === null || typeof data !== "object") return false;
  const type = (data as { type?: unknown }).type;
  return typeof type === "string" && FORWARDED_TO_INNER_TYPES.has(type);
}

/** What a ``shell:open`` from an inner page comes to at the root. */
export type RootOpenDecision =
  | { readonly kind: "select"; readonly chatId: string | null }
  | { readonly kind: "forward" }
  | { readonly kind: "not-an-open" };

/**
 * A ``shell:open`` whose path is a root path (``/`` or ``/?chat=<id>``) is the root's to answer
 * by selecting the chat in place; any other path (a sub-agent view) is the shell's. The address
 * form the tabbed shell took is nobody's now and is forwarded for the shell to refuse.
 */
export function rootOpenDecision(data: unknown): RootOpenDecision {
  if (data === null || typeof data !== "object") return { kind: "not-an-open" };
  const message = data as { type?: unknown; path?: unknown };
  if (message.type !== SHELL_OPEN) return { kind: "not-an-open" };
  if (typeof message.path !== "string") return { kind: "forward" };
  const target = new URL(message.path, "http://root.invalid");
  if (target.pathname !== "/") return { kind: "forward" };
  return { kind: "select", chatId: selectionFromSearch(target.search) };
}

/** What the root does with what its inner pages said, beyond hearing them. */
export interface InnerFrameRelay {
  /** The page in ``inner`` is gone, or is a fresh page now (its frame loaded): what it said goes with it. */
  forgetPage(inner: MessageEventSource): void;
  /** The shell greeted the root, having forgotten what the root said: what the root last told for its pages is
   *  told again. */
  repeatToShell(): void;
}

/** A kept report's word in a message: the report and whether the page says yes; null for any other message, and for
 *  one that carries no boolean. */
function keptReportOf<Report extends { readonly type: string; readonly field: string }>(
  reports: readonly Report[],
  data: unknown,
): { readonly report: Report; readonly isYes: boolean } | null {
  if (data === null || typeof data !== "object") return null;
  const message = data as Record<string, unknown>;
  const report = reports.find((kept) => kept.type === message.type);
  const isYes = report === undefined ? undefined : message[report.field];
  return report === undefined || typeof isYes !== "boolean" ? null : { report, isYes };
}

function isMessageOfType(data: unknown, type: string): data is Record<string, unknown> {
  return data !== null && typeof data === "object" && (data as { type?: unknown }).type === type;
}

/** The iframe in this document whose page is ``inner``; null when there is none. */
function frameOf(inner: MessageEventSource): HTMLIFrameElement | null {
  for (const frame of document.querySelectorAll("iframe")) {
    if (frame.contentWindow === inner) return frame;
  }
  return null;
}

/** Pass an inner page's ``shell:avatar-flight`` up to the shell, its box put in the root's own viewport; answer the
 *  page no at once when there is no box, or no frame to put it by. */
function forwardAvatarFlight(inner: Window, data: Record<string, unknown>): void {
  const box = pageBoxOf(data.box);
  const frame = frameOf(inner);
  if (box === null || frame === null) {
    inner.postMessage({ type: SHELL_AVATAR_FLIGHT_TAKEN, isTaken: false }, "*");
    return;
  }
  window.parent.postMessage(
    { type: SHELL_AVATAR_FLIGHT, box: boxInFramingViewport(box, frame), sentAt: data.sentAt },
    "*",
  );
}

/**
 * Start forwarding. ``isInnerWindow`` says whether a message's source is one of the root's
 * inner frames, and ``innerWindows`` lists them; the root's frame pool answers both.
 * ``selectChat`` is the root's own selection, for a sibling chat an inner page asks for.
 */
export function startInnerFrameRelay(
  isInnerWindow: (source: MessageEventSource | null) => boolean,
  innerWindows: () => readonly Window[],
  selectChat: (chatId: string | null) => void,
): InnerFrameRelay {
  const kept = KEPT_REPORTS.map((report) => {
    const tellShell = (isYes: boolean): void => {
      if (window.parent !== window) window.parent.postMessage({ type: report.type, [report.field]: isYes }, "*");
    };
    const pages: PageReports<MessageEventSource> = makePageReports(tellShell);
    return { ...report, tellShell, pages };
  });
  window.addEventListener("message", (event: MessageEvent) => {
    if (window.parent !== window && event.source === window.parent) {
      if (!isForwardedToInnerFrames(event.data)) return;
      for (const inner of innerWindows()) inner.postMessage(event.data, "*");
      return;
    }
    if (event.source === null || !isInnerWindow(event.source)) return;
    const said = keptReportOf(kept, event.data);
    if (said !== null) {
      said.report.pages.note(event.source, said.isYes);
      return;
    }
    if (isMessageOfType(event.data, SHELL_AVATAR_FLIGHT)) {
      if (window.parent !== window) forwardAvatarFlight(event.source as Window, event.data);
      return;
    }
    const decision = rootOpenDecision(event.data);
    if (decision.kind === "select") {
      selectChat(decision.chatId);
      return;
    }
    if (window.parent === window || !isForwardedToShell(event.data)) return;
    window.parent.postMessage(event.data, "*");
  });
  return {
    forgetPage: (inner) => {
      for (const report of kept) report.pages.forget(inner);
    },
    repeatToShell: () => {
      for (const report of kept) {
        const told = report.pages.told();
        if (told !== null) report.tellShell(told);
      }
    },
  };
}

/** Hand the shell's handshake to the root to ``inner``, one of its inner pages, as the shell hands it to the root. */
export function handHandshakeDown(inner: Window, handshake: ShellHandshake): void {
  inner.postMessage({ type: SHELL_HANDSHAKE, ...handshake }, "*");
}
