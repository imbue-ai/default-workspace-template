/**
 * Host-driven focus for embedded ttyd terminals -- one of the sanctioned cross-frame
 * messaging boundaries (see test_embed_ratchets.py).
 *
 * The patched ttyd client (mngr_ttyd's vendored web client) never takes focus on its
 * own -- an embedded pane that focused itself would let a background terminal
 * reconnect-looping against a dead tmux session steal the composer's focus several
 * times a second. Instead, the HOST decides when the user navigated to a pane
 * (a tab activation, the chat card flipping to its terminal face) and asks the client
 * to focus via this message. The shell sends it to every pane it activates, knowing
 * nothing about which app is behind it: a page that has somewhere to put the keyboard
 * takes it (the terminal app's page passes it to ttyd, the chat root to its composer,
 * through ``app_contract.ts``'s ``onFocusRequest``), and any other ignores the type.
 *
 * The boundary's whole contract: OUTBOUND only (no listener is ever registered here),
 * exactly one payload-free message shape, addressed only to iframes inside a
 * workspace-owned container element the caller passes. The target origin is "*"
 * because the message carries nothing a third party could use and the pane's
 * proxied origin is not statically knowable.
 */

// Posted more than once because the iframe may still be mounting or its client still
// connecting when the user navigates to it (the client only listens while connected).
// The message is idempotent, and panes that are not ttyd ignore it.
const FOCUS_RETRY_DELAYS_MS = [0, 300, 1000];

/** The one message type this boundary posts. */
export const FRAME_FOCUS_REQUEST = "ttyd-focus";

export interface FrameFocusOptions {
  /** Asked before each post; a post it answers false for is dropped. */
  readonly isStillWanted?: () => boolean;
  /** Called right after each post that was made. */
  readonly onPosted?: () => void;
}

/** Ask the first iframe under ``container`` to take focus (a ttyd client focuses its terminal; any other page
 *  that has nowhere to put the keyboard ignores it). Answers a function that drops the posts still pending. */
export function requestFrameFocus(container: HTMLElement | null, options: FrameFocusOptions = {}): () => void {
  if (container === null) return () => undefined;
  const timers = FOCUS_RETRY_DELAYS_MS.map((delay) =>
    setTimeout(() => {
      if (options.isStillWanted?.() === false) return;
      const target = container.querySelector("iframe")?.contentWindow;
      if (target === null || target === undefined) return;
      target.postMessage({ type: FRAME_FOCUS_REQUEST }, "*");
      options.onPosted?.();
    }, delay),
  );
  return () => timers.forEach(clearTimeout);
}
