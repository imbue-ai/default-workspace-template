/* Card (docs/system/design-system.md): a raised surface with the default edge and the xl radius -- a tile that
 * opens something, a group of settings, a person. `interactive` gives it the neutral hover and pressed fills and the
 * raised shadow of a thing you press; its focus ring stands 2px clear.
 *
 * A class builder: a card's content and element vary too much for a component to add anything. The leading `card`
 * class is a bare marker. Keep every utility name a contiguous literal. */

export interface CardOptions {
  interactive?: boolean;
  extra?: string;
}

const CARD_BASE = "card rounded-xl border border-default bg-surface-raised";
const CARD_INTERACTIVE =
  "cursor-pointer text-left shadow-raised transition-colors duration-base ease-out hover:bg-neutral-hover " +
  "active:bg-neutral-pressed focus-ring-gap";

export function cardClass(options: CardOptions = {}): string {
  const { interactive = false, extra = "" } = options;
  const parts = [CARD_BASE];
  if (interactive) parts.push(CARD_INTERACTIVE);
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}
