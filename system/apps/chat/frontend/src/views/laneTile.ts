/** A provider lane as a compact tile: its mark, its name and a short line. */

import m from "mithril";

import { cardClass } from "@imbue/workspace-ui/src/components/Card";
import type { Lane } from "../models/Providers";
import { providerMark } from "./providerMarks";

/** Provider artwork, outside the icon scale. */
export const PROVIDER_MARK_SIZE = 22;
/** A provider's name and the line beside or under it, on a tile and on the provider page's rows alike. */
export const PROVIDER_TITLE_CLASS = "truncate type-title";
export const PROVIDER_CAPTION_CLASS = "truncate type-caption text-content-subtle";

/** What each tile says under the provider's name: shorter than the chooser's own line, which has a row to itself. */
const TILE_LINE_BY_LANE: Readonly<Record<string, string>> = {
  anthropic: "Pro, Max or Ultra",
  openai: "ChatGPT plan",
  google: "Google account",
  grok: "Cursor sign-in",
  "opencode-go": "Open models",
  openrouter: "Many providers",
  "api-key": "Any provider",
};

/** A lane tile: a card you press. */
const TILE_CLASS = cardClass({ interactive: true, extra: "flex items-center gap-2.5 px-3 py-2" });

export interface LaneTileAttrs {
  onclick: () => void;
  /** The hook a test finds the tile by. */
  [hook: `data-${string}`]: string;
}

export function laneTile(lane: Lane, attrs: LaneTileAttrs): m.Vnode {
  return m("button", { key: lane.id, type: "button", class: TILE_CLASS, ...attrs }, [
    m("span", { class: "first-run-mark", "aria-hidden": "true" }, m.trust(providerMark(lane.id, PROVIDER_MARK_SIZE))),
    m("span", { class: "flex min-w-0 flex-1 flex-col text-left" }, [
      m("span", { class: PROVIDER_TITLE_CLASS }, lane.provider_name),
      m("span", { class: PROVIDER_CAPTION_CLASS }, TILE_LINE_BY_LANE[lane.id] ?? lane.subtitle),
    ]),
  ]);
}
