/**
 * The page patterns the built-in apps share (docs/system/design-system.md): a page's column and header, a section's
 * heading, a list row, links, a toolbar, a stat tile, and what a page or a section says when it has nothing to show.
 * Built from tokens and the other components; keep every utility name a contiguous literal.
 */

import m from "mithril";

import { Button } from "./Button";

/** The column a page's content reads in: centred, its own width, the page's margins. Each page adds its gap. */
export const PAGE_COLUMN_CLASS = "mx-auto flex max-w-[1040px] flex-col px-4 py-6 sm:px-7";

/** A section's heading: label text, sentence case, faint. */
export const SECTION_HEADING_CLASS = "type-label text-content-subtlest";

/** A row of a list that opens something: the row radius, the neutral hover and pressed fills, the inside ring. */
export const LIST_ROW_CLASS =
  "cursor-pointer rounded-md no-underline transition-colors duration-base ease-out hover:bg-neutral-hover " +
  "active:bg-neutral-pressed focus-ring-inside";

export interface ListRowOptions {
  /** The row for what is on screen now: the selected fill, held under the pointer and the press. Mark the element
   *  `aria-current` as well. */
  current?: boolean;
  extra?: string;
}

const LIST_ROW_CURRENT =
  "cursor-pointer rounded-md no-underline bg-surface-selected text-content transition-colors duration-base ease-out focus-ring-inside";

/** A row of a list or a sidebar, and the same row as the current one. */
export function listRowClass(options: ListRowOptions = {}): string {
  const parts = [options.current === true ? LIST_ROW_CURRENT : LIST_ROW_CLASS];
  if (options.extra !== undefined && options.extra !== "") parts.push(options.extra);
  return parts.join(" ");
}

/** A link that stands on its own (a "View conversation", a back link): the accent, underlined under the pointer. */
export const LINK_CLASS = "text-content-accent hover:underline active:text-accent-pressed focus-ring-gap";

/** A link inside a sentence: the accent, always underlined so it reads apart from the words around it. */
export const LINK_IN_TEXT_CLASS =
  "text-content-accent underline underline-offset-2 hover:text-accent-hover active:text-accent-pressed focus-ring-gap";

/** A link in a breadcrumb trail: quieter than a link in the text, since it only leads back. */
export const CRUMB_LINK_CLASS = "text-content-subtle hover:text-content hover:underline focus-ring-gap";

/** The strip of controls across the top of a page: small ghost buttons and what they act on, on the page. */
export const TOOLBAR_CLASS = "flex shrink-0 items-center gap-1 bg-surface px-3 py-1";

/** The line a section of a page shows in place of a list it has nothing for. */
export const EMPTY_NOTE_CLASS = "type-body text-content-subtlest";

/** The top of a page: its one big title, and a line of what it is under it. */
export function pageHeader(title: m.Children, subtitle: m.Children = null): m.Vnode {
  return m("header", { class: "flex flex-col gap-1" }, [
    m("h1", { class: "type-display text-content" }, title),
    subtitle === null ? null : m("p", { class: "type-body text-content-subtle" }, subtitle),
  ]);
}

/** One figure of a summary strip: the number large, what it counts under it. */
export function statTile(value: string | number, label: string, isBad: boolean): m.Vnode {
  return m("div", { class: "flex flex-col gap-0.5" }, [
    m("span", { class: `type-heading ${isBad ? "text-content-danger" : "text-content"}` }, String(value)),
    m("span", { class: "type-caption text-content-subtle" }, label),
  ]);
}

export interface EmptyStateAction {
  label: string;
  onclick: () => void;
  /** The way out is what the page is waiting on (start the agent, choose a provider): the primary button. */
  primary?: boolean;
  /** It is under way (a retry in flight): the button stays put but does not act. */
  readonly?: boolean;
  /** The button's own marker. */
  extra?: string;
}

export interface EmptyStateOptions {
  /** A caption under the title, the why or the what next. */
  detail?: m.Children;
  action?: EmptyStateAction | null;
  /** The title says something failed: it reads in the danger text. */
  isFailure?: boolean;
  /** It sits on the scrim (the overview), not on a surface: the inverse text. */
  isOnScrim?: boolean;
  /** Attributes for the element itself: a data marker, a role. */
  attrs?: m.Attributes;
}

function titleColor(options: EmptyStateOptions): string {
  if (options.isFailure === true) return "text-content-danger";
  return options.isOnScrim === true ? "text-content-inverse-subtle" : "text-content-subtle";
}

/** What a page or a list says when there is nothing in it, or when it could not be had, centred in the space it
 *  would fill: a line in body text, an optional caption under it, and an optional way out. `extra` places it and
 *  carries its marker. A section of a page with nothing in it says so in one line instead (`EMPTY_NOTE_CLASS`). */
export function emptyState(extra: string, title: m.Children, options: EmptyStateOptions = {}): m.Vnode {
  const { detail = null, action = null } = options;
  const detailColor = options.isOnScrim === true ? "text-content-inverse-subtle" : "text-content-subtlest";
  return m("div", { ...options.attrs, class: `flex flex-col items-center gap-1 text-center ${extra}` }, [
    m("div", { class: `type-body ${titleColor(options)}` }, title),
    detail === null || detail === "" ? null : m("div", { class: `max-w-[360px] type-caption ${detailColor}` }, detail),
    action === null
      ? null
      : m(
          Button,
          {
            sm: true,
            variant: action.primary === true ? "primary" : "secondary",
            extra: `mt-3 ${action.extra ?? ""}`,
            readonly: action.readonly === true,
            onclick: action.onclick,
          },
          action.label,
        ),
  ]);
}

export interface LoadingStateOptions {
  /** One line in a section or a form, at the start of its row, rather than centred in the space it will fill. */
  isNote?: boolean;
  /** Attributes for the element itself: a data marker. */
  attrs?: m.Attributes;
}

/** What a page, a list or a section shows while what it shows is on its way: the turning ring and a line saying
 *  what is coming ("Loading your routines…"), in the empty state's place and type. `extra` places it and carries its
 *  marker. */
export function loadingState(extra: string, label: string, options: LoadingStateOptions = {}): m.Vnode {
  const layout = options.isNote === true ? "flex items-center gap-2" : "flex items-center justify-center gap-2";
  return m("div", { role: "status", ...options.attrs, class: `${layout} type-body text-content-subtlest ${extra}` }, [
    m("span", { class: "spinner spinner--sm", "aria-hidden": "true" }),
    m("span", label),
  ]);
}
