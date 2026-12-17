/**
 * The cards that hang above the tray's entries (the multiplayer spec, sections 6.3 and 6.4): menus, the same as every
 * other menu on the desktop. Resting the pointer on an entry opens its card, which stays while the pointer is on the
 * entry or the card; the desktop's one menu does the opening, placing and closing (the shared menu's hover trigger),
 * and the person, agent and resource cards supply its rows.
 */

/** Which card is open: a person's (by roster key), the agent's, or the resource gauge's. */
export type OpenCard =
  { readonly kind: "person"; readonly key: string } | { readonly kind: "agent" } | { readonly kind: "resources" };

/** A card's width: the menu's own, wide enough for a name, a status line and a desktop's row. */
export const CARD_WIDTH_PX = 216;
