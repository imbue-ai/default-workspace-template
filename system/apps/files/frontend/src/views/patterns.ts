/**
 * The page patterns Files shares with the other built-in apps (Routines, Getting Started, the Onboarding checklist),
 * built to one recipe in each until the shared library carries them: a section heading, a toolbar, and an empty
 * state.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";

/** A section's heading: label text, sentence case, faint. */
export const SECTION_HEADING_CLASS = "type-label text-content-faint";

/** The strip of controls across the top of a page: small ghost buttons and what they act on, on the page. */
export const TOOLBAR_CLASS = "flex shrink-0 items-center gap-1 bg-surface-page px-3 py-1";

export interface EmptyStateAction {
  label: string;
  onclick: () => void;
}

/** What a page or a list says when there is nothing in it: a line in body text, an optional caption under it, and
 *  an optional way out. `extra` places it and carries its marker. */
export function emptyState(
  extra: string,
  title: string,
  detail: string = "",
  action: EmptyStateAction | null = null,
): m.Vnode {
  return m("div", { class: `flex flex-col items-center gap-1 text-center ${extra}` }, [
    m("div", { class: "type-body text-content-secondary" }, title),
    detail === "" ? null : m("div", { class: "max-w-[360px] type-caption text-content-faint" }, detail),
    action === null ? null : m(Button, { sm: true, extra: "mt-3", onclick: action.onclick }, action.label),
  ]);
}
