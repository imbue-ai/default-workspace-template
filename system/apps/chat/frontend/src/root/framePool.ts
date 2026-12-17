/**
 * The chat root's inner frames: one iframe of ``/<chat-id>`` per chat the root has shown this
 * session, the selected one visible and the rest hidden, so switching back is instant.
 *
 * Bounded: past ``MAX_HELD_FRAMES`` the frame shown longest ago is destroyed. Each page is handed
 * the shell's handshake to the root through the relay, as it loads. A frame that is destroyed or
 * loads again holds a different page from then on, or none, and the pool says so (``onPageGone``),
 * so that what the root kept of the page that was there goes with it. A hidden frame is told
 * ``hidden``, and the shown one ``shown`` or ``hidden`` as the shell says the root is, through the
 * page's embed API (the two documents share an origin), which is what the page keys its presence
 * reports on, so a chat held here but not on screen counts as open-but-hidden, like a minimized
 * window's page. Creating a frame starts the read of its chat's transcript beside the page's own
 * load (``transcriptPrefetch.ts``).
 */

import type { ShellHandshake } from "@imbue/workspace-ui/src/app_contract";
import { getBasePath } from "@imbue/workspace-ui/src/base-path";
import type { ChatPageEmbedApi } from "../embedApi";
import type { FailureLines } from "../views/failure-lines";
import { handHandshakeDown } from "./relay";
import type { TranscriptPrefetch } from "./transcriptPrefetch";

export const MAX_HELD_FRAMES = 4;

// What the shell grants an app page's frame (the PAGE_FRAME_SANDBOX of its live pages layer); a
// nested frame can hold no more than its parent, so this asks for the same.
const FRAME_SANDBOX =
  "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals";
// The microphone too, and the screen wake lock dictation holds on a phone: the chat's manifest declares the
// microphone, so the shell delegates both to the root's frame, and the page that dictates is the one nested here.
const FRAME_ALLOW = "clipboard-read; clipboard-write; microphone; screen-wake-lock";

interface HeldFrame {
  frame: HTMLIFrameElement;
  lastShownAt: number;
  isLoaded: boolean;
}

export class InnerFramePool {
  private readonly held = new Map<string, HeldFrame>();
  private shownChatId: string | null = null;
  private handshake: ShellHandshake | null = null;
  // Whether the shell says the root is on screen; null until the root has been told.
  private isRootShown: boolean | null = null;
  private isCompact = false;

  /** ``onPageGone`` is told the window of a frame whose page is gone: the frame was destroyed, or loaded, which
   *  makes whatever it holds a fresh page. */
  constructor(
    private readonly container: HTMLElement,
    private readonly transcripts: TranscriptPrefetch,
    private readonly onPageGone: (inner: Window) => void = () => undefined,
  ) {}

  /** Whether ``source`` is the window of one of this pool's frames. */
  isInnerWindow(source: MessageEventSource | null): boolean {
    if (source === null) return false;
    for (const { frame } of this.held.values()) {
      if (frame.contentWindow === source) return true;
    }
    return false;
  }

  /** The windows of this pool's frames. */
  innerWindows(): Window[] {
    const windows: Window[] = [];
    for (const { frame } of this.held.values()) {
      if (frame.contentWindow !== null) windows.push(frame.contentWindow);
    }
    return windows;
  }

  /** Show ``chatId`` (creating its frame on first sight), hiding whatever was shown; null shows nothing. */
  show(chatId: string | null): void {
    const isNewFrame = chatId !== null && !this.held.has(chatId);
    if (isNewFrame) this.create(chatId);
    const previous = this.shownChatId;
    this.shownChatId = chatId;
    if (previous !== null && previous !== chatId) this.tell(previous, "hidden");
    for (const [heldId, held] of this.held) {
      held.frame.hidden = heldId !== chatId;
    }
    if (chatId !== null) {
      const held = this.held.get(chatId);
      if (held !== undefined) held.lastShownAt = Date.now();
      if (this.isRootShown) this.tell(chatId, "shown");
      // A new page takes the keyboard as it loads; one switched back to has to be handed it, or the
      // keyboard stays on the list row that picked it and the chat does not count as focused.
      if (!isNewFrame && previous !== chatId && this.isRootShown) this.api(chatId)?.focus();
    }
    this.evict();
  }

  /** The shell's word on whether the root is on screen, passed to the shown page. */
  setRootShown(isShown: boolean): void {
    this.isRootShown = isShown;
    if (this.shownChatId !== null) this.tell(this.shownChatId, isShown ? "shown" : "hidden");
  }

  /** Whether the root draws its phone layout, passed to every page (now and as each loads). */
  setCompact(isCompact: boolean): void {
    this.isCompact = isCompact;
    for (const chatId of this.held.keys()) this.api(chatId)?.setCompact(isCompact);
  }

  /** The handshake the shell gave the root, handed to every page (now and as each loads). */
  setHandshake(handshake: ShellHandshake): void {
    this.handshake = handshake;
    for (const chatId of this.held.keys()) this.introduce(chatId);
  }

  /** Drop a chat's frame (the chat was deleted). */
  destroy(chatId: string): void {
    const held = this.held.get(chatId);
    if (held === undefined) return;
    // Read before the frame leaves the document, which takes its window from it.
    const inner = held.frame.contentWindow;
    held.frame.remove();
    this.held.delete(chatId);
    this.transcripts.drop(chatId);
    if (this.shownChatId === chatId) this.shownChatId = null;
    if (inner !== null) this.onPageGone(inner);
  }

  heldChatIds(): string[] {
    return [...this.held.keys()];
  }

  private create(chatId: string): void {
    this.transcripts.start(chatId);
    const frame = document.createElement("iframe");
    frame.src = `${getBasePath()}/${encodeURIComponent(chatId)}`;
    frame.title = "Chat";
    frame.setAttribute("sandbox", FRAME_SANDBOX);
    frame.setAttribute("allow", FRAME_ALLOW);
    frame.className = "chat-root-frame absolute inset-0 h-full w-full border-0";
    frame.dataset.chatId = chatId;
    frame.hidden = true;
    const held: HeldFrame = { frame, lastShownAt: Date.now(), isLoaded: false };
    frame.addEventListener("load", () => {
      held.isLoaded = true;
      // Before the handshake, which a page that has an agent working, or holds the avatar out of sight,
      // answers by saying so again.
      if (frame.contentWindow !== null) this.onPageGone(frame.contentWindow);
      this.api(chatId)?.setCompact(this.isCompact);
      this.introduce(chatId);
      // The shown chat is told only once the root knows whether it is itself on screen: a page told hidden takes it
      // to be so, and may say so to the shell (a first word of not holding the avatar).
      if (this.shownChatId !== chatId) this.tell(chatId, "hidden");
      else if (this.isRootShown !== null) this.tell(chatId, this.isRootShown ? "shown" : "hidden");
    });
    this.held.set(chatId, held);
    this.container.appendChild(frame);
  }

  /** Hand ``text`` to the live composer of ``chatId``'s page; false when the page is not loaded yet (the caller
   *  then stores the draft where the page's composer reads it on mount). */
  draftInto(chatId: string, text: string): boolean {
    const api = this.api(chatId);
    if (api === null) return false;
    api.prependDraft(text);
    return true;
  }

  /** Tell ``failure`` in the notice over ``chatId``'s composer; false when its page is not loaded. */
  tellFailure(chatId: string, failure: FailureLines): boolean {
    const api = this.api(chatId);
    if (api === null) return false;
    api.tellFailure(failure);
    return true;
  }

  /** Hand ``hint`` to the live composer of ``chatId``'s page as its placeholder, focused; false when the page is not
   *  loaded yet (the caller then stores the hint where the page's composer reads it on mount). */
  hintComposer(chatId: string, hint: string): boolean {
    const api = this.api(chatId);
    if (api === null) return false;
    api.hintComposer(hint);
    return true;
  }

  /** Attach ``files`` to what the shown chat's composer holds; false when no loaded chat is shown. */
  attachToShown(files: readonly File[]): boolean {
    if (this.shownChatId === null) return false;
    const api = this.api(this.shownChatId);
    if (api === null) return false;
    api.attachFiles(files);
    return true;
  }

  /** Hand the keyboard to the shown chat's page (``ChatPageEmbedApi.focus``); false when no loaded chat is shown. */
  focusShown(): boolean {
    if (this.shownChatId === null) return false;
    const api = this.api(this.shownChatId);
    if (api === null) return false;
    api.focus();
    return true;
  }

  private api(chatId: string): ChatPageEmbedApi | null {
    const held = this.held.get(chatId);
    if (held === undefined || !held.isLoaded) return null;
    return held.frame.contentWindow?.chatPageEmbed ?? null;
  }

  private introduce(chatId: string): void {
    const held = this.held.get(chatId);
    const inner = held?.frame.contentWindow;
    if (this.handshake === null || held === undefined || !held.isLoaded || inner == null) return;
    handHandshakeDown(inner, this.handshake);
  }

  private tell(chatId: string, what: "shown" | "hidden"): void {
    const api = this.api(chatId);
    if (api === null) return;
    if (what === "shown") api.shown();
    else api.hidden();
  }

  private evict(): void {
    while (this.held.size > MAX_HELD_FRAMES) {
      let oldest: [string, HeldFrame] | null = null;
      for (const entry of this.held) {
        if (entry[0] === this.shownChatId) continue;
        if (oldest === null || entry[1].lastShownAt < oldest[1].lastShownAt) oldest = entry;
      }
      if (oldest === null) return;
      this.destroy(oldest[0]);
    }
  }
}
