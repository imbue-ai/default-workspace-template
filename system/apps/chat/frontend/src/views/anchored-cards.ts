/**
 * Cards from outside the transcript that stand right after an agent message: a part of the conversation of their
 * own, placed by the message each names. What a card is, and what it shows, is its owner's business.
 */

import m from "mithril";
import type { TranscriptEvent } from "../models/Response";
import { railNodeAttrs } from "./agent-rail";
import { isGenuineUserTurn } from "./turn-grouping";

export interface AnchoredCard {
  key: string;
  /** The agent message the card goes after. */
  afterEventId: string;
  /** Read when the part holding the card renders, so it redraws with the state it is read from. */
  render: () => m.Vnode;
}

/** A card as a part of the conversation, keyed by the card: a box on the agent's line, which stops at its edges. */
export function renderAnchoredCard(card: AnchoredCard): m.Vnode {
  const key = `card-${card.key}`;
  return m("div", { key, class: "anchored-card", ...railNodeAttrs("box") }, card.render());
}

/** Whether the event starts a new turn: a person's message, or a switch to another agent (which may carry the
 *  person's message folded into it, with no message event of its own). */
function isTurnBoundary(event: TranscriptEvent): boolean {
  return event.type === "agent_switch" || isGenuineUserTurn(event);
}

/** The drawn message a card goes after: its anchor when the page draws it, else the nearest earlier drawn message of
 *  the anchor's turn, else the next one; null when the anchor is not loaded or nothing of its turn is drawn. */
function placementOf(
  anchorIndex: number,
  events: readonly TranscriptEvent[],
  drawnEventIds: ReadonlySet<string>,
): string | null {
  for (let i = anchorIndex; i >= 0 && !isTurnBoundary(events[i]); i--) {
    if (drawnEventIds.has(events[i].event_id)) return events[i].event_id;
  }
  for (let i = anchorIndex + 1; i < events.length && !isTurnBoundary(events[i]); i++) {
    if (drawnEventIds.has(events[i].event_id)) return events[i].event_id;
  }
  return null;
}

/** Cards by the drawn agent message each goes after, each anchor's cards in the order given. ``drawnEventIds`` are
 *  the agent messages the page draws. */
export function placeCards(
  cards: readonly AnchoredCard[],
  events: readonly TranscriptEvent[],
  drawnEventIds: ReadonlySet<string>,
): ReadonlyMap<string, readonly AnchoredCard[]> {
  const placement = new Map<string, AnchoredCard[]>();
  if (cards.length === 0) return placement;
  const indexByEventId = new Map(events.map((event, index) => [event.event_id, index]));
  for (const card of cards) {
    const anchorIndex = indexByEventId.get(card.afterEventId);
    if (anchorIndex === undefined) continue;
    const placedAfter = placementOf(anchorIndex, events, drawnEventIds);
    if (placedAfter === null) continue;
    placement.set(placedAfter, [...(placement.get(placedAfter) ?? []), card]);
  }
  return placement;
}
