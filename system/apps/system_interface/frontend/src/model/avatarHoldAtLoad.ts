/**
 * Whether a page may hold the floating avatar out of sight from its first draw (``shell:avatar-hold``), as the
 * shell's server writes it on the page (``system-interface-avatar-hold-possible-at-load``, from what the app that
 * serves the first run's provider page answers as the page is served). While one may, the shell keeps the avatar out
 * of sight from its load until a page has said whether it holds it, so a page about to hold it never finds it shown.
 * It stops waiting sooner once the shell has landed, has this client's layout, and no page of the app the avatar
 * stands for is open in this client, since no page that would say anything is loading (``views/App.ts``).
 */

export const AVATAR_HOLD_POSSIBLE_AT_LOAD_META_NAME = "system-interface-avatar-hold-possible-at-load";

/** How long, from the shell's load on a page that says a page may hold the avatar, the avatar waits out of sight for
 *  a page's first word on holding it at most: for a page that is slow to load, or a page of another app that says
 *  nothing. A page's first word ends the wait at once. */
export const AVATAR_FIRST_WORD_WAIT_MS = 10_000;

/** Whether this page says a page may hold the avatar from its first draw (``AVATAR_HOLD_POSSIBLE_AT_LOAD_META_NAME``). */
export function isAvatarHoldPossibleAtLoad(): boolean {
  return (
    document.querySelector(`meta[name="${AVATAR_HOLD_POSSIBLE_AT_LOAD_META_NAME}"]`)?.getAttribute("content") ===
    "true"
  );
}
