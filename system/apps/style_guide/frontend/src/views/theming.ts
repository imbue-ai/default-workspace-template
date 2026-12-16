/**
 * The Theming group: what a theme of contract 2 sets (docs/system/design-system.md, "Themes"), every part a theme
 * can style (docs/system/blueprint/workspace-themes/, section 4.2) with where the catalog shows it, and the page kit
 * a plain-HTML page wears. The page wears the workspace's theme like any page built on the tokens, so under a theme
 * every swatch and control above is that theme's.
 */

import m from "mithril";

import { LINK_CLASS } from "@imbue/workspace-ui/src/components/page";
import { PARTS, type Part } from "@imbue/workspace-ui/src/themes/parts";
import { STANDARD_THEME_ID } from "@imbue/workspace-ui/src/themes/themeClient";

import type { ColorPreview } from "../models/colorPreview";
import { relayToLoadedFrame, THEME_RELAY_ATTRIBUTE } from "../models/themeRelay";
import { caption, code, type CatalogGroup, type CatalogSection } from "./catalog";

/** The catalog section each part is shown in; a part missing here is drawn only by the shell or by another app. */
export const PART_SECTIONS: Partial<Record<Part, string>> = {
  button: "buttons",
  field: "fields",
  select: "pickers",
  checkbox: "choices",
  switch: "choices",
  menu: "menu",
  "menu-item": "menu",
  "menu-separator": "menu",
  dialog: "dialogs",
  "dialog-header": "dialogs",
  "dialog-title": "dialogs",
  "dialog-actions": "dialogs",
  tooltip: "tooltips",
  badge: "badges",
  tile: "cards",
  "list-row": "page-patterns",
  "person-avatar": "avatars",
};

/** Where a part the catalog does not show is drawn. */
function drawnBy(part: Part): string {
  if (part === "avatar") return "the pinned chat's avatar";
  return "the desktop and its windows (the shell)";
}

/** The theme the page wears now: what the theme client marked on ``<html>``. */
export function wornThemeId(doc: Document = document): string {
  return doc.documentElement.getAttribute("data-ui-theme") ?? STANDARD_THEME_ID;
}

function jumpTo(id: string): (event: MouseEvent) => void {
  return (event) => {
    event.preventDefault();
    document.getElementById(id)?.scrollIntoView({ behavior: "instant", block: "start" });
  };
}

function themeTokensSection(): CatalogSection {
  const sets: readonly [string, m.Children][] = [
    ["Color roles", ["the roles of the Colors section, ", code("--color-surface"), " to ", code("--color-scrim")]],
    [
      "Color keys",
      [
        "the ",
        code("--color-key-*"),
        " with their ",
        code("-c"),
        " and ",
        code("-h"),
        " numbers, only for a palette of its own: every family step and every computed state follows",
      ],
    ],
    ["Type", [code("--font-sans"), ", ", code("--font-control"), ", ", code("--font-mono"), " and the weights"]],
    ["Shape and depth", ["the radii and the three shadows"]],
    [
      "Desktop hooks",
      [
        "a ",
        code("--desk-*"),
        " hook where a piece's look is a theming decision (the window radius, the title bar, the taskbar, desktop " +
          "icons), defaulting to a system token",
      ],
    ],
  ];
  return {
    id: "theme-tokens",
    toc: "What a theme sets",
    title: "What a theme sets",
    desc: [
      "A theme (theme contract 2) restyles the workspace by setting the system's tokens, never an app's classes. ",
      code("workspace_color = true"),
      " in its ",
      code("theme.toml"),
      " makes it take the workspace color, and a theme built on one that does takes it too unless it says " +
        "otherwise; the default theme takes it, Classic Mac and Windows 2000 set keys of their own. Spacing, motion " +
        "and layout aren't themeable.",
    ],
    body: () =>
      m(
        "div",
        { class: "grid grid-cols-[minmax(150px,auto)_1fr] items-baseline gap-x-6 gap-y-2" },
        sets.flatMap(([label, what]) => [
          m("span", { class: "type-label text-content" }, label),
          m("span", { class: "type-body text-content-subtle" }, what),
        ]),
      ),
  };
}

function partsSection(labelOf: (sectionId: string) => string): CatalogSection {
  return {
    id: "theme-parts",
    toc: "Parts",
    title: "Parts a theme can style",
    desc: [
      "Beyond the tokens, a theme styles these named parts, each marked ",
      code('data-part="<name>"'),
      " in the markup, never an app's class names. Pick a theme with Change theme... on the desktop's " +
        "right-click menu and every swatch and control on this page shows it; the shell's theme gallery shows the " +
        "window chrome and the desktop.",
    ],
    body: () =>
      m(
        "div",
        { class: "grid grid-cols-[minmax(150px,auto)_1fr] items-center gap-x-6 gap-y-1.5" },
        PARTS.flatMap((part) => {
          const section = PART_SECTIONS[part];
          return [
            m("div", { id: `part-${part}` }, caption(part)),
            section === undefined
              ? m("span", { class: "type-caption text-content-subtlest" }, drawnBy(part))
              : m(
                  "a",
                  {
                    href: `#${section}`,
                    "data-part-section": section,
                    class: `type-caption ${LINK_CLASS}`,
                    onclick: jumpTo(section),
                  },
                  `Shown under ${labelOf(section)}`,
                ),
          ];
        }),
      ),
  };
}

function pageKitSection(preview: ColorPreview): CatalogSection {
  return {
    id: "page-kit",
    toc: "Plain pages",
    title: "Plain pages: the page kit",
    desc: [
      "An app page built as plain HTML rather than on the shared components loads the page kit, ",
      code("/_static/workspace_theme.css"),
      " and ",
      code("/_static/workspace_theme.js"),
      ", from its own origin. It reads the same tokens and fonts, and draws plain controls as the system's " +
        "components: ",
      code('<button data-variant="...">'),
      " (primary, secondary, ghost, accent, destructive, and on a dark surface primary-inverse, secondary-inverse and " +
        "ghost-inverse), text inputs, selects, checkboxes; elements " +
        "marked ",
      code('data-part="tile"'),
      ", ",
      code('"list-row"'),
      ", ",
      code('"badge"'),
      " (with ",
      code("data-tone"),
      "), ",
      code('"menu"'),
      ", ",
      code('"dialog"'),
      " and ",
      code('"tooltip"'),
      "; the ",
      code(".banner"),
      " (with ",
      code("data-tone"),
      ") and ",
      code(".toast"),
      " classes; and the ",
      code("type-*"),
      " classes. The script wears the workspace's theme and color. This frame is such a page: plain markup, the kit " +
        "and nothing else.",
    ],
    body: () =>
      m("iframe", {
        id: "page-kit-frame",
        src: "/page-kit-sample",
        title: "A plain page wearing the page kit",
        [THEME_RELAY_ATTRIBUTE]: "",
        // A fixed demo frame, tall enough for the sample page.
        class: "block h-180 w-full rounded-xl border border-border bg-surface",
        onload: (event: Event) => {
          const frame = event.currentTarget as HTMLIFrameElement;
          relayToLoadedFrame(frame);
          preview.applyToFrame(frame);
        },
      }),
  };
}

/** The Theming group; ``labelOf`` names a catalog section by its contents-list label. */
export function themingGroup(labelOf: (sectionId: string) => string, preview: ColorPreview): CatalogGroup {
  return {
    id: "theming",
    label: "Theming",
    description: "How a theme reaches what is on this page, and how a plain page wears it.",
    sections: [themeTokensSection(), partsSection(labelOf), pageKitSection(preview)],
  };
}
