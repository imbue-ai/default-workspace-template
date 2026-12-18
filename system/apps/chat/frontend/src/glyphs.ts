/**
 * The chat app's names for a few of the shared icon set's glyphs (workspace-ui ``components/icons``), as vnodes.
 */

import m from "mithril";
import { icon, type IconName, type IconSize } from "@imbue/workspace-ui/src/components/icons";

function glyph(name: IconName, size: IconSize): m.Vnode {
  return m.trust(icon(name, { size })) as m.Vnode;
}

/** Two people, for a room: a chat among the workspace's people rather than with an agent. */
export function peopleGlyph(size: IconSize = 14): m.Vnode {
  return glyph("people", size);
}

export function listGlyph(size: IconSize = 20): m.Vnode {
  return glyph("menu", size);
}

export function slidersGlyph(size: IconSize = 20): m.Vnode {
  return glyph("sliders", size);
}
