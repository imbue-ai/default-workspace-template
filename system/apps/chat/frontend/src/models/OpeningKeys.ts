/**
 * The keys that walk the first conversation's docked suggestions while the composer keeps focus: the suggestion they
 * have reached in each chat, and what a key does to it (``openingKeyStep``, which holds the rules).
 */

/** A key pressed in the composer, as the opening reads it. */
export interface OpeningKeyPress {
  key: string;
  // No Alt, Ctrl, Meta or Shift held with it.
  isPlain: boolean;
  isDraftEmpty: boolean;
}

/** What a key does to the opening: the suggestion it leaves reached, the one it picks, and whether it was the
 *  opening's alone (the composer then does nothing with it). */
export interface OpeningKeyStep {
  reached: number | null;
  picked: number | null;
  isConsumed: boolean;
}

// Keys that are only held with another, or that switch a lock: pressing one changes nothing.
const MODIFIER_KEYS: ReadonlySet<string> = new Set([
  "Alt",
  "AltGraph",
  "CapsLock",
  "Control",
  "Fn",
  "FnLock",
  "Hyper",
  "Meta",
  "NumLock",
  "ScrollLock",
  "Shift",
  "Super",
  "Symbol",
  "SymbolLock",
]);

const reachedIndexByChat = new Map<string, number>();

/** The place of the suggestion the keys have reached among the chat's ``count``, or null for none. */
export function openingReachedIndex(chatId: string, count: number): number | null {
  const reached = reachedIndexByChat.get(chatId);
  return reached !== undefined && reached < count ? reached : null;
}

/** Let go of the suggestion the keys reached: the opening goes, a pill is clicked, or the composer loses focus or
 *  its draft changes. */
export function releaseOpeningKeys(chatId: string): void {
  reachedIndexByChat.delete(chatId);
}

/**
 * What ``press`` does to an opening of ``count`` suggestions with ``reached`` reached:
 *
 * - ArrowUp from an empty draft reaches the suggestion nearest the composer, then climbs and stops at the top.
 * - ArrowDown comes back down and, past the nearest, returns to the text.
 * - Enter picks the reached one: plain Enter whatever the send chord is set to, as it presses a focused button.
 * - Escape lets the reached one go.
 * - Any other key lets it go and goes on to the draft, as does a key pressed with a modifier. A modifier or a lock
 *   key pressed alone changes nothing.
 *
 * With none reached, every key but ArrowUp from an empty draft is the composer's.
 */
export function openingKeyStep(press: OpeningKeyPress, reached: number | null, count: number): OpeningKeyStep {
  const unchanged: OpeningKeyStep = { reached, picked: null, isConsumed: false };
  const released: OpeningKeyStep = { reached: null, picked: null, isConsumed: false };
  if (MODIFIER_KEYS.has(press.key)) return unchanged;
  if (!press.isPlain) return released;
  switch (press.key) {
    case "ArrowUp":
      if (reached !== null) return { reached: Math.max(reached - 1, 0), picked: null, isConsumed: true };
      return press.isDraftEmpty && count > 0 ? { reached: count - 1, picked: null, isConsumed: true } : unchanged;
    case "ArrowDown":
      if (reached === null) return unchanged;
      return { reached: reached + 1 < count ? reached + 1 : null, picked: null, isConsumed: true };
    case "Enter":
      return reached === null ? unchanged : { reached: null, picked: reached, isConsumed: true };
    case "Escape":
      return reached === null ? unchanged : { reached: null, picked: null, isConsumed: true };
    default:
      return released;
  }
}

/** Apply ``press`` to the chat's opening of ``count`` suggestions: the place of the one it picks, if any, and whether
 *  the key was the opening's alone. */
export function pressOpeningKey(
  chatId: string,
  press: OpeningKeyPress,
  count: number,
): { picked: number | null; isConsumed: boolean } {
  const step = openingKeyStep(press, openingReachedIndex(chatId, count), count);
  if (step.reached === null) reachedIndexByChat.delete(chatId);
  else reachedIndexByChat.set(chatId, step.reached);
  return { picked: step.picked, isConsumed: step.isConsumed };
}

export function resetOpeningKeysForTests(): void {
  reachedIndexByChat.clear();
}
