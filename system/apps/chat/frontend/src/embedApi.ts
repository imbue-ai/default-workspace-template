import type { SpeechDetector, SpeechDetectorOptions } from "@imbue/workspace-voice/src/speechDetector";
import type { FailureLines } from "./views/failure-lines";
import type { EventsResponse } from "./models/Response";

/**
 * What a chat page exposes on its window for the chat root that frames it.
 *
 * The root (``root/``) and a chat page share an origin, so the root drives the page directly
 * rather than by messaging (desktop-interface plan section 9.1): it says when the page is shown
 * and hidden by calling these. The shell's handshake alone goes down as a message (the root's
 * relay hands it on), since the page's app contract reads it. The page's replies --
 * ``shell:focused``, ``shell:open``, and the ``minds:`` messages -- travel up as messages, which
 * the root's relay forwards to the shell. Calls also go the other way (``ChatRootEmbedApi``): a page the root frames
 * asks the root for the provider chooser its no-provider notice offers, for a coach mark at the chat list's New chat
 * button, since the chooser and the button are the root's, and for the microphone and voice detector its dictation
 * listens through.
 */

export interface ChatPageEmbedApi {
  /** The root is showing this page. */
  shown(): void;
  /** The root has hidden this page (another chat is selected, or the root itself is hidden). */
  hidden(): void;
  /** Put ``text`` in this page's composer above whatever is there, unsent (the root's ``draft`` param). */
  prependDraft(text: string): void;
  /** Tell ``failure`` in the notice over this page's composer: something the root did for this chat failed. */
  tellFailure(failure: FailureLines): void;
  /** Show ``hint`` as the composer's placeholder until the next send, and focus it (the multiplayer spec, section
   *  9.2: "How do you want to change <app>?"). */
  hintComposer(hint: string): void;
  /** Whether the root draws its phone layout, which the page's composer follows (``compactLayout.ts``). */
  setCompact(isCompact: boolean): void;
  /** Attach ``files`` to what this page's composer holds, as if they had been picked there. */
  attachFiles(files: readonly File[]): void;
  /** Take the keyboard, as a page does when it first loads: its composer, else the page itself. A touch device's
   *  goes to the page itself, since focusing the composer there raises a keyboard nobody asked for. The root
   *  calls it when it switches to a page it already held, so the chat the user picked counts as focused. */
  focus(): void;
  /** A person pressed a key or the pointer in the root around this page while the root shows it: they are at the
   *  window this chat is on, which the page reports as its own input (``presence.ts``). */
  noteInput(): void;
}

/** What the chat root exposes on its window for the chat pages it frames, which call in the same way. */
export interface ChatRootEmbedApi {
  /** The read of the chat's newest events the root started as it created the page's frame, handed over once (later
   *  calls answer null), so the page's first load does not wait for its own request (``root/transcriptPrefetch.ts``). */
  takeTranscriptSnapshot(chatId: string): Promise<EventsResponse> | null;
  /** Open the root's provider chooser for the chat on screen, which awaits its first send with nothing signed in
   *  (``models/firstSendChooser.ts``): the chooser the root opens by itself, opened again from the chat's notice. */
  chooseProviderForFirstSend(): void;
  /** Point a coach mark at the chat list's New chat button, which pulses while the mark is up; in the phone
   *  layout the list's drawer opens first. */
  showNewChatCoachMark(): void;
  /** Open the microphone for a page's dictation, in the root's frame, so switching chats does not ask for it again
   *  (``root/rootDictation.ts``). */
  openMicrophone(constraints: MediaStreamConstraints): Promise<MediaStream>;
  /** Create the voice detector a page's dictation listens through, in the root's frame, on the microphone the root
   *  opened; the root releases a page's detectors when that page's frame goes (``root/rootDictation.ts``). */
  createSpeechDetector(options: SpeechDetectorOptions, page: Window): Promise<SpeechDetector>;
}

declare global {
  interface Window {
    chatPageEmbed?: ChatPageEmbedApi;
    chatRootEmbed?: ChatRootEmbedApi;
  }
}

/** The chat root framing this page, or null for a page the shell frames itself, or one visited directly. */
export function framingChatRoot(): ChatRootEmbedApi | null {
  if (typeof window === "undefined" || window.parent === window) return null;
  try {
    return window.parent.chatRootEmbed ?? null;
  } catch {
    // A parent of another origin (the shell's frame) cannot be read, and is no chat root.
    return null;
  }
}
