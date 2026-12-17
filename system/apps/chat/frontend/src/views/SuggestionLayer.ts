/**
 * The layer the chat's strip of suggestions floats in: its line and, while they are shown, its pills, over the end
 * of the transcript, directly above the composer (``views/ChatSuggestions.ts`` draws what it holds).
 *
 * It is the last thing in the transcript's scroll element and sticks to that element's bottom edge. So the
 * transcript keeps its full height and scrolls underneath, the layer's own height is the room at the transcript's
 * end that lets the last reply be scrolled clear of the strip, and a wheel or a finger on a pill scrolls the
 * transcript. The scroll engine is told which element it is (``views/transcript-scroll-engine.ts``).
 *
 * The layer takes no clicks, only its strip does: the space beside it belongs to the transcript underneath, which
 * shows there and, blurred, behind the strip (``style.css``'s ``suggestion-layer``). A list of pills taller than
 * the layer's share of the transcript's height scrolls inside it. The layer is always drawn, with nothing in it and
 * no height while the chat has no strip.
 *
 * The strip sits at the left, and its pills' words start where the composer's own text does
 * (``views/suggestion-alignment.ts``).
 */

import m from "mithril";
import { ChatSuggestions } from "./ChatSuggestions";
import { followComposerText } from "./suggestion-alignment";
import type { ComposerTextFollower } from "./suggestion-alignment";

export interface SuggestionLayerAttrs {
  chatId: string;
  /** Told the layer's element once it is drawn, and null as it goes. */
  onElement?: (element: HTMLElement | null) => void;
}

// Pushed to the scroll element's end and stuck to its bottom edge, at most 60% of its height. It clips the pills'
// rise, which starts them a little low: let out, that would lengthen the transcript's scroll for the rise, and a
// transcript kept at its end would go up and back down. Only up and down: what is drawn behind the strip reaches a
// little past its sides.
const LAYER_CLASS =
  "suggestion-layer sticky bottom-0 z-floating mt-auto flex max-h-[60%] w-full flex-col overflow-y-clip";

export function SuggestionLayer(): m.Component<SuggestionLayerAttrs> {
  let follower: ComposerTextFollower | null = null;

  return {
    oncreate(vnode) {
      const layer = vnode.dom as HTMLElement;
      follower = followComposerText(layer);
      follower.afterDraw();
      vnode.attrs.onElement?.(layer);
    },

    onupdate() {
      follower?.afterDraw();
    },

    onremove(vnode) {
      follower?.stop();
      follower = null;
      vnode.attrs.onElement?.(null);
    },

    view({ attrs }) {
      return m("div", { class: LAYER_CLASS }, m(ChatSuggestions, { chatId: attrs.chatId }));
    },
  };
}
