/**
 * The first conversation's opening: the start suggestions the first-run chat offers under its welcome's "How do you
 * want to start?", docked above the composer (``views/OpeningSuggestions.ts``) rather than floated over the end of
 * the transcript, with the composer keeping the keyboard (``views/first-run-opening.ts``).
 *
 * They rise in the first time they are drawn on the page, and are drawn in place after that.
 *
 * The keys walk the suggestions while the composer keeps focus (``openingKeyStep``): ArrowUp from an empty draft
 * reaches the one nearest the composer, then climbs; ArrowDown comes back, and past the nearest returns to the text;
 * Enter picks the one reached; Escape lets it go, and so does any other key, which then goes on to the draft, and so
 * does the composer losing focus or its draft changing.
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

// Keys that are only held with another: pressing one changes nothing.
const MODIFIER_KEYS: ReadonlySet<string> = new Set(["Alt", "AltGraph", "Control", "Meta", "Shift"]);

const reachedIndexes = new Map<string, number>();
const enteredChatIds = new Set<string>();

/** The place of the suggestion the keys have reached among the chat's ``count``, or null for none. */
export function openingReachedIndex(chatId: string, count: number): number | null {
  const reached = reachedIndexes.get(chatId);
  return reached !== undefined && reached < count ? reached : null;
}

/** Let go of the suggestion the keys reached: the opening goes, a pill is clicked, or the composer loses focus or
 *  its draft changes. */
export function releaseOpeningKeys(chatId: string): void {
  reachedIndexes.delete(chatId);
}

/** Whether the chat's opening is drawn for the first time on this page, and so rises in; true once per chat. */
export function takeOpeningEntrance(chatId: string): boolean {
  if (enteredChatIds.has(chatId)) return false;
  enteredChatIds.add(chatId);
  return true;
}

/** What ``press`` does to an opening of ``count`` suggestions with ``reached`` reached. Plain Enter picks the reached
 *  one whatever the send chord is set to, as it presses a focused button. */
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
  if (step.reached === null) reachedIndexes.delete(chatId);
  else reachedIndexes.set(chatId, step.reached);
  return { picked: step.picked, isConsumed: step.isConsumed };
}

export function resetFirstRunOpeningForTests(): void {
  reachedIndexes.clear();
  enteredChatIds.clear();
}
