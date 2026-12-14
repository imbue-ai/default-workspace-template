/**
 * A window's name where it is drawn beside its icon. A preview frame's title ("Sketch: Book Tracker") names its kind,
 * which the dashed outline in the icon's place already says: beside the outline only the name shows, and the kind
 * stays for a screen reader, which is not shown the outline.
 */

import m from "mithril";
import type { AppRecord } from "../model/records";

/** A preview frame's title split at its first ": ": the kind ("Sketch:") and the name after it; a title without the
 *  kind is all name. */
export function previewTitleParts(title: string): { readonly kind: string | null; readonly name: string } {
  const at = title.indexOf(": ");
  return at < 0 ? { kind: null, name: title } : { kind: title.slice(0, at + 1), name: title.slice(at + 2) };
}

/** ``title`` as drawn beside ``app``'s window icon: a preview frame's name, its kind read out but not shown. */
export function windowName(app: AppRecord | undefined, title: string): m.Children {
  if (app?.window.title_bar !== "preview") return title;
  const { kind, name } = previewTitleParts(title);
  return kind === null ? title : [m("span", { class: "sr-only" }, `${kind} `), name];
}
