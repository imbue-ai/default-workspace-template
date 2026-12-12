/**
 * Whether the workspace's first run is not over yet, as the shell's server writes it on the page
 * (`system-interface-first-run-unfinished`, from the tour record: the shell has not yet put the onboarding checklist
 * up, which it does once the first conversation has ended and the agent has worked, or at the show-around tour's
 * end). Until then a page may still play the first-run welcome, whose character flies into the floating avatar, so
 * the shell keeps the avatar out of sight from its load until a page has said whether it holds it
 * (`shell:avatar-hold`).
 */

export const FIRST_RUN_UNFINISHED_META_NAME = "system-interface-first-run-unfinished";

/** How long, from the shell's load in a workspace whose first run is not over, the floating avatar waits out of sight
 *  for a page's first word on holding it, for a desktop where no page that would say one is open. */
export const AVATAR_FIRST_WORD_WAIT_MS = 3000;

/** Whether this page says the workspace's first run is not over (``FIRST_RUN_UNFINISHED_META_NAME``). */
export function isFirstRunUnfinished(): boolean {
  return document.querySelector(`meta[name="${FIRST_RUN_UNFINISHED_META_NAME}"]`)?.getAttribute("content") === "true";
}
