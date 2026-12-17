/**
 * When the Imbue Studio chrome is told to ring one of its controls for the show-around tour
 * (``minds:highlight-chrome``). The tour names the control as its card changes, but the card's bubble then travels to
 * the control, and the rings the shell draws itself are away until the bubble arrives (``views/TourCard.ts``). So the
 * chrome's ring keeps the same time: while the bubble travels the chrome is told to ring nothing, and it is told
 * the control once the bubble has had its time to arrive. With nothing travelling (no card on screen yet, or a reader
 * who asks for less motion) the chrome is told at once.
 */

import type { ChromeAnchor } from "./tourCards";

export interface ChromeRingDependencies {
  /** Tell the chrome which of its controls to ring, or to ring none. */
  readonly send: (anchor: ChromeAnchor | null) => void;
  /** How long the tour's bubble takes to reach what it shows next, in ms, or null when nothing travels. */
  readonly travelMs: () => number | null;
}

/** What the tour calls to have a control of the chrome ringed, or the ring cleared: the chrome hears of a control
 *  once the bubble is there, and of a ring to clear at once. */
export function chromeRingAfterTravel(deps: ChromeRingDependencies): (anchor: ChromeAnchor | null) => void {
  /** What the chrome was last told, and the telling that waits for the bubble. */
  let told: ChromeAnchor | null = null;
  let waiting: ReturnType<typeof setTimeout> | null = null;

  function tell(anchor: ChromeAnchor | null): void {
    if (anchor === told) return;
    told = anchor;
    deps.send(anchor);
  }

  return (anchor) => {
    if (waiting !== null) clearTimeout(waiting);
    waiting = null;
    const travelMs = anchor === null ? null : deps.travelMs();
    if (travelMs === null) {
      tell(anchor);
      return;
    }
    // The ring on the control the last card was about goes as the bubble sets off.
    tell(null);
    waiting = setTimeout(() => {
      waiting = null;
      tell(anchor);
    }, travelMs);
  };
}
