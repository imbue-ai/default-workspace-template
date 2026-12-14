/* Card (docs/system/design-system.md): a raised surface with the default edge and the xl radius -- a tile that
 * opens something, a group of settings, a person. `interactive` gives it the neutral hover and pressed fills; its
 * focus ring stands 2px clear. It casts no shadow: a card sits on the page, not above it.
 *
 * A class builder: a card's content and element vary too much for a component to add anything. The leading `card`
 * class is a bare marker. Keep every utility name a contiguous literal. */

export interface CardOptions {
  interactive?: boolean;
  extra?: string;
}

const CARD_BASE = "card rounded-xl border border-border bg-surface-raised";
const CARD_INTERACTIVE =
  "cursor-pointer text-left transition-colors duration-base ease-out hover:bg-neutral-hover " +
  "active:bg-neutral-pressed focus-ring-gap";

export interface TileOptions {
  /** The chosen one of a set: the selected edge, doubled by a ring of the same colour. */
  selected?: boolean;
  /** An "add" or "none" tile: a dashed edge on no surface. */
  dashed?: boolean;
  disabled?: boolean;
  extra?: string;
}

const TILE_BASE =
  "tile rounded-xl border text-left transition-colors duration-base ease-out focus-ring-gap " +
  "disabled:opacity-disabled disabled:cursor-not-allowed aria-disabled:opacity-disabled aria-disabled:cursor-not-allowed";
const TILE_ENABLED = "cursor-pointer hover:bg-neutral-hover active:bg-neutral-pressed";
const TILE_DISABLED = "opacity-disabled cursor-not-allowed";
const TILE_SELECTED = "border-border-selected ring-2 ring-border-selected";

/** A tile picked from a set (a wallpaper, a theme, an avatar): a card you press, whose chosen one wears the
 *  selected edge and a 2px ring of it. The fill never says "chosen", since a tile's content is often a picture. */
export function tileClass(options: TileOptions = {}): string {
  const { selected = false, dashed = false, disabled = false, extra = "" } = options;
  const parts = [TILE_BASE, dashed ? "border-dashed bg-transparent" : "bg-surface-raised"];
  parts.push(selected ? TILE_SELECTED : dashed ? "border-border-strong" : "border-border");
  parts.push(disabled ? TILE_DISABLED : TILE_ENABLED);
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}

export function cardClass(options: CardOptions = {}): string {
  const { interactive = false, extra = "" } = options;
  const parts = [CARD_BASE];
  if (interactive) parts.push(CARD_INTERACTIVE);
  if (extra !== "") parts.push(extra);
  return parts.join(" ");
}
