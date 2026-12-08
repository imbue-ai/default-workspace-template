/**
 * The Foundations group: the design tokens and the icon set (docs/system/design-system.md).
 *
 * Every token comes from ``tokens.css`` itself (``models/tokens.ts``) and is drawn through an inline ``var(--...)``
 * style, so a new token appears here unedited and every swatch shows the value the page wears: the workspace
 * color, the theme, and the color the picker is trying. The type roles are listed by hand: each is a utility, and
 * the Tailwind scanner only emits a utility it can read as a literal in the source.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";
import {
  alertDotIcon,
  icon,
  ICON_NAMES,
  type IconSize,
  spinnerIcon,
  statusDoneIcon,
  statusPendingIcon,
  statusRingIcon,
  stopIcon,
  warningIcon,
} from "@imbue/workspace-ui/src/components/icons";
import { inputClass } from "@imbue/workspace-ui/src/components/Input";
import { FIELD_PART } from "@imbue/workspace-ui/src/themes/parts";
import { contrast, KEY_NAMES } from "@imbue/workspace-ui/src/themes/workspaceColor";

import { colorPairGroups, type ColorPairRow } from "../models/colorPairs";
import { normalizeHex, type ColorPreview } from "../models/colorPreview";
import { resolvedColor } from "../models/resolvedColor";
import { themeValue } from "../models/themeValues";
import {
  roleName,
  sectionTokens,
  sentenceCase,
  type ColorGroup,
  type DeclaredToken,
  type DesignTokens,
} from "../models/tokens";
import { caption, code, demoRow, subCaption, type CatalogGroup, type CatalogSection } from "./catalog";

/** A type role: its utility (written out in full so the scanner sees it), its spec, and what it is for. */
interface TypeRole {
  readonly utility: string;
  readonly className: string;
  readonly sample: string;
  readonly spec: string;
  readonly use: string;
}

export const TYPE_ROLES: readonly TypeRole[] = [
  {
    utility: "type-display",
    className: "type-display text-content",
    sample: "The one big title on a page",
    spec: "24/29 bold",
    use: "the one big title on a page",
  },
  {
    utility: "type-heading",
    className: "type-heading text-content",
    sample: "A dialog or app page title",
    spec: "20/24 bold",
    use: "dialog and app page titles",
  },
  {
    utility: "type-title",
    className: "type-title text-content",
    sample: "A card or tile title",
    spec: "14/17 bold",
    use: "card, tile, person and window-tile titles; desktop icon labels",
  },
  {
    utility: "type-label",
    className: "type-label text-content",
    sample: "A field label or a section header",
    spec: "14/17 medium",
    use: "field labels; section headers, in sentence case",
  },
  {
    utility: "type-body",
    className: "type-body text-content",
    sample: "Body: all reading text, including menus, lists, dropdown options, the chat and empty states.",
    spec: "14/20 regular",
    use: "all reading text",
  },
  {
    utility: "type-control",
    className: "type-control text-content",
    sample: "Buttons and segments",
    spec: "mono 13/16 medium",
    use: "buttons, segmented controls, window titles, taskbar entries",
  },
  {
    utility: "type-caption",
    className: "type-caption text-content",
    sample: "Caption: helper text, statuses, tooltips, the tray bubble.",
    spec: "12/17 regular",
    use: "helper text, statuses, tooltips",
  },
  {
    utility: "type-caption-tight",
    className: "type-caption-tight text-content",
    sample: "Caption tight: badges",
    spec: "12/14 regular",
    use: "badges",
  },
  {
    utility: "type-micro",
    className: "type-micro text-content",
    sample: "Micro: the resource gauge's labels, tags",
    spec: "10/12 regular",
    use: "the resource gauge's labels, tags",
  },
];

/** The spacing steps a view writes (``p-3``, ``gap-1.5``): the 4px grid and its half-steps. */
const SPACING_STEPS: readonly number[] = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 8, 10, 12];

/** The token sections a section of this group draws; any other section of ``tokens.css`` gets a table of its own. */
const SHOWN_SECTIONS: readonly string[] = [
  "Type",
  "Type roles",
  "Spacing",
  "Sizes",
  "Shape",
  "Elevation",
  "Focus",
  "States",
  "Motion",
  "Layers",
];

function valueIn(tokens: readonly DeclaredToken[], name: string): string {
  return tokens.find((token) => token.name === name)?.value ?? "?";
}

/** A value as the page wears it on one line, with the standard value struck through after it when a theme changed it. */
function inlineValue(name: string, declared: string): m.Children {
  const themed = themeValue(name);
  const value = (text: string, extra: string): m.Vnode =>
    m("code", { class: `type-caption type-literal wrap-break-word ${extra}` }, text);
  return themed === null || themed === declared
    ? value(declared, "text-content-subtle")
    : [value(themed, "text-content-subtle"), " ", value(declared, "text-content-subtlest line-through")];
}

/** A token's value as the page wears it, and, when a theme has changed it, the standard value under it. */
function valueCaptions(name: string, declared: string): m.Children {
  const themed = themeValue(name);
  return themed === null || themed === declared
    ? subCaption(declared)
    : [
        subCaption(themed),
        m("code", { class: "block type-caption type-literal text-content-subtlest line-through" }, declared),
      ];
}

/** What a token's comment in ``tokens.css`` says it is for, as a quiet line; nothing for a bare group word. */
function noteLine(token: DeclaredToken, groupLabel = ""): m.Children {
  const note = token.note;
  if (note === "" || note.toLowerCase() === groupLabel.toLowerCase() || !note.includes(" ")) return null;
  return m("p", { class: "type-caption text-content-subtlest" }, note);
}

// ---- Color --------------------------------------------------------------------------------------------------

/** The utility a view writes for a color role (``color-content-subtle`` is ``text-content-subtle``). */
export function colorUtility(name: string): string {
  const role = roleName(name);
  // The focus ring is an outline, not an edge.
  if (role.endsWith("-focused")) return `outline-${role}`;
  if (role === "border" || role.startsWith("border-")) return `border-${role}`;
  if (role === "content" || role.startsWith("content-")) return `text-${role}`;
  return `bg-${role}`;
}

/** A color as the page wears it now, and its contrast with the surface under it ("4.8:1"). */
function contrastWith(content: string, surface: string, revision: number): string | null {
  const fg = resolvedColor(content, revision);
  const bg = resolvedColor(surface, revision);
  if (fg === null || bg === null || fg.includes(" ") || bg.includes(" ")) return null;
  return `${contrast(fg, bg).toFixed(1)}:1`;
}

/** A value as written, without the spaces a wrapped line leaves inside its brackets. */
function tidy(value: string): string {
  return value.replace(/\(\s+/g, "(").replace(/\s+\)/g, ")");
}

/** The names a role goes by: its utility, then its variable. */
function roleNames(name: string, nameClass: string, variableClass: string): m.Vnode {
  return m("div", { class: "whitespace-nowrap" }, [
    m("code", { class: `type-caption type-literal font-medium select-all ${nameClass}` }, colorUtility(name)),
    m("code", { class: `ml-2 type-caption type-literal select-all ${variableClass}` }, `--${name}`),
  ]);
}

/** A role's id, given to its first appearance only: content colors show on several surfaces. */
function firstId(name: string, seen: Set<string>): Record<string, string> {
  if (seen.has(name)) return {};
  seen.add(name);
  return { id: `color-${roleName(name)}`, class: "color-swatch" };
}

/** The left cell: the surface (or edge, or fill) as a swatch, its names, its value and what it is for. */
function swatchCell(row: ColorPairRow, groupLabel: string, seen: Set<string>, revision: number): m.Vnode {
  if (row.token === null) {
    return m("td", { class: "py-3 pr-6 align-top" }, [
      m("p", { class: "type-caption text-content-subtle" }, ["On the page (", code("bg-surface"), ")"]),
    ]);
  }
  const token = row.token;
  const sampleStyle =
    row.kind === "border"
      ? { backgroundColor: "var(--color-surface)", boxShadow: `inset 0 0 0 2px var(--${token.name})` }
      : { backgroundColor: `var(--${token.name})` };
  const now = resolvedColor(token.name, revision);
  const ids = firstId(token.name, seen);
  return m("td", { class: "py-3 pr-6 align-top" }, [
    m("div", { ...ids, class: `flex items-start gap-3 ${ids.class ?? ""}` }, [
      m("div", {
        "data-color-sample": "",
        class: `size-10 shrink-0 rounded-md ${row.kind === "border" ? "" : "border border-border-subtle"}`,
        style: sampleStyle,
      }),
      m("div", { class: "min-w-0" }, [
        roleNames(token.name, "text-content", "text-content-subtlest"),
        m("div", { class: "mt-0.5" }, [
          inlineValue(token.name, tidy(token.value)),
          now === null || now === tidy(token.value)
            ? null
            : [" ", m("code", { class: "color-now type-caption type-literal text-content" }, now)],
        ]),
        noteLine(token, groupLabel),
      ]),
    ]),
  ]);
}

/** The right cell: the surface itself, with every content color that goes on it written in that color. */
function contentCell(row: ColorPairRow, seen: Set<string>, revision: number): m.Vnode {
  if (row.contents.length === 0) return m("td", { class: "py-3 align-top" });
  const surface = row.token?.name ?? "color-surface";
  return m(
    "td",
    { class: "py-3 align-top" },
    m(
      "div",
      {
        "data-on-surface": roleName(surface),
        class: "flex flex-col gap-2 rounded-md border border-border-subtle px-3 py-2.5",
        style: { backgroundColor: `var(--${surface})` },
      },
      row.contents.map((content) => {
        const ratio = contrastWith(content.name, surface, revision);
        const now = resolvedColor(content.name, revision);
        const ids = firstId(content.name, seen);
        return m("div", { ...ids, "data-color-sample": "", style: { color: `var(--${content.name})` } }, [
          roleNames(content.name, "", ""),
          m(
            "code",
            { class: "block type-caption type-literal wrap-break-word" },
            [tidy(content.value), now === tidy(content.value) ? null : now, ratio]
              .filter((part) => part !== null)
              .join(" · "),
          ),
        ]);
      }),
    ),
  );
}

/** The picker: a color, or its hex, tried on the whole page; and a way back to the workspace's own. */
function colorPicker(preview: ColorPreview): m.Vnode {
  const workspaceHex = preview.workspaceHex();
  const isDraftInvalid = preview.draft !== "" && normalizeHex(preview.draft) === null;
  const status =
    preview.picked === null
      ? "Showing the workspace's own color. Pick one to see every color on this page derived from it."
      : preview.movedTo !== null
        ? `Moved to ${preview.movedTo} so its text reads.`
        : `Trying ${preview.picked}: every color on this page is derived from it.`;
  return m("div", { id: "color-picker", class: "mb-8 flex flex-col gap-3 rounded-xl bg-surface-sunken p-4" }, [
    m("label", { for: "color-picker-hex", class: "type-label text-content" }, "Try a workspace color"),
    m("div", { class: "flex flex-wrap items-center gap-3" }, [
      m("input", {
        type: "color",
        id: "color-picker-swatch",
        "aria-label": "Pick a color",
        value: preview.picked ?? workspaceHex,
        class:
          "h-control-md w-14 cursor-pointer rounded-lg border border-border bg-surface-raised p-1 focus-ring-edge",
        oninput: (event: Event) => {
          const value = (event.target as HTMLInputElement).value;
          if (preview.pick(value)) preview.draft = value;
        },
      }),
      m(
        "div",
        { class: "w-36" },
        m("input", {
          ...FIELD_PART,
          id: "color-picker-hex",
          class: inputClass({ mono: true }),
          value: preview.draft,
          placeholder: workspaceHex === "" ? "#rrggbb" : workspaceHex,
          spellcheck: false,
          "aria-invalid": isDraftInvalid ? "true" : undefined,
          oninput: (event: Event) => {
            preview.draft = (event.target as HTMLInputElement).value;
            preview.pick(preview.draft);
          },
        }),
      ),
      m(
        Button,
        { id: "color-picker-reset", disabled: preview.picked === null, onclick: () => preview.reset() },
        "Use the workspace's color",
      ),
    ]),
    m("p", { id: "color-picker-status", class: "type-caption text-content-subtle" }, status),
    m(
      "div",
      { class: "flex flex-wrap gap-4" },
      KEY_NAMES.map((name) =>
        m("div", { id: `key-${name}`, class: "flex items-center gap-1.5" }, [
          m("span", {
            class: "size-icon rounded-sm",
            style: { backgroundColor: `var(--color-key-${name})` },
          }),
          m("code", { class: "type-caption type-literal text-content-subtle" }, `--color-key-${name}`),
        ]),
      ),
    ),
  ]);
}

function colorsSection(tokens: DesignTokens, preview: ColorPreview): CatalogSection {
  return {
    id: "colors",
    toc: "Colors",
    title: "Color roles",
    desc: [
      "The workspace color is the primary; the other keys are computed from it, and every other color is a step of " +
        "their families. Roles are named by the layer they paint: surface, content, border. Views use them: ",
      code("bg-surface-primary-bold text-content-on-primary"),
      ", ",
      code("text-content-subtle"),
      ", ",
      code("border-border"),
      "; hand-written CSS reads ",
      code("var(--color-surface-primary-bold)"),
      ". A pale surface takes its content-on color, a bold surface and the inverse surface take content-inverse, " +
        "and the primary takes content-on-primary; each content swatch is drawn on the surface it goes on, with the " +
        "value the page wears.",
    ],
    body: () => {
      const seen = new Set<string>();
      return [
        colorPicker(preview),
        m("table", { class: "color-table w-full border-collapse text-left" }, [
          m(
            "thead",
            m("tr", [
              m("th", { class: "w-1/2 pb-1 pr-6 type-label text-content-subtlest" }, "Surface"),
              m("th", { class: "pb-1 type-label text-content-subtlest" }, "Content on it"),
            ]),
          ),
          colorPairGroups(tokens.colorGroups.flatMap((group) => group.colors)).map((group) =>
            m("tbody", { class: "color-group", "data-color-group": group.label }, [
              m("tr", m("th", { colspan: 2, class: "pt-6 pb-1 type-label text-content" }, group.label)),
              group.rows.map((row) =>
                m("tr", { class: "border-t border-border-subtle" }, [
                  swatchCell(row, group.label, seen, preview.revision),
                  contentCell(row, seen, preview.revision),
                ]),
              ),
            ]),
          ),
        ]),
      ];
    },
  };
}

function familiesSection(tokens: DesignTokens, preview: ColorPreview): CatalogSection {
  return {
    id: "color-families",
    toc: "Color families",
    title: "Color families",
    desc: [
      "Twelve steps per family, 1 the lightest, on one lightness ladder shared by every family, at its key's hue. The " +
        "roles above name steps of these (",
      code("--color-surface"),
      " is ",
      code("--color-neutral-1"),
      "); a view uses a role, not a step. The first chip is the key.",
    ],
    body: () =>
      m(
        "div",
        { class: "flex flex-col gap-4" },
        tokens.families.map((family) =>
          m("div", { id: `family-${family.name}`, class: "color-family flex flex-col gap-1" }, [
            m("span", { class: "type-label text-content" }, sentenceCase(family.name)),
            m("div", { class: "flex items-end gap-1" }, [
              m("div", { class: "flex w-14 shrink-0 flex-col items-center gap-1" }, [
                m("div", {
                  "data-color-key": "",
                  class: "h-10 w-full rounded-sm",
                  style: { backgroundColor: `var(--color-key-${family.name})` },
                  ...hoverTooltipAttrs(`--color-key-${family.name}`, "below", {
                    detail: resolvedColor(`color-key-${family.name}`, preview.revision),
                  }),
                }),
                m("span", { class: "type-caption text-content-subtlest" }, "key"),
              ]),
              family.steps.map((step) =>
                m("div", { class: "flex min-w-0 flex-1 flex-col items-center gap-1" }, [
                  m("div", {
                    id: `step-${step.name}`,
                    "data-color-step": "",
                    class: "h-10 w-full rounded-sm border border-border-subtle",
                    style: { backgroundColor: `var(--${step.name})` },
                    ...hoverTooltipAttrs(`--${step.name}`, "below", {
                      detail: resolvedColor(step.name, preview.revision) ?? step.value,
                    }),
                  }),
                  m(
                    "span",
                    { class: "type-caption text-content-subtlest" },
                    step.name.slice(`color-${family.name}-`.length),
                  ),
                ]),
              ),
            ]),
          ]),
        ),
      ),
  };
}

/** The surface a family's states start from: the page for neutral, the inverse surface for inverse, the bold
 *  surface for the rest. */
function restingSurface(family: string): string {
  if (family === "neutral") return "color-surface";
  if (family === "inverse") return "color-surface-inverse";
  return `color-surface-${family}-bold`;
}

function statesSection(tokens: DesignTokens): CatalogSection {
  const families = Array.from(new Set(tokens.states.map((token) => token.family)));
  const chip = (variable: string, label: string, id: string): m.Vnode =>
    m("div", { class: "flex flex-col items-center gap-1" }, [
      m("div", {
        id,
        class: "h-10 w-20 rounded-lg border border-border-subtle",
        style: { backgroundColor: `var(--${variable})` },
      }),
      m("span", { class: "type-caption text-content-subtlest" }, label),
    ]);
  return {
    id: "color-states",
    toc: "Hover and pressed",
    title: "Hover and pressed",
    desc: [
      "States are computed, never stored: hover and pressed move along the color's own family by an even contrast " +
        "step, lighter only for a dark color. Write them as ",
      code("hover:bg-neutral-hover active:bg-neutral-pressed"),
      " (and the same for primary, accent, success, warning, danger and inverse). Every hover has a pressed.",
    ],
    body: () =>
      m(
        "div",
        { class: "flex flex-col" },
        families.map((family) =>
          demoRow(
            sentenceCase(family),
            m("div", { id: `state-${family}`, class: "flex flex-wrap items-end gap-3" }, [
              chip(restingSurface(family), "rest", `state-${family}-rest`),
              tokens.states
                .filter((token) => token.family === family)
                .map((token) => chip(token.name, token.state, `state-${family}-${token.state}`)),
              caption(`hover:bg-${family}-hover active:bg-${family}-pressed`, "self-center"),
            ]),
          ),
        ),
      ),
  };
}

// ---- Type ----------------------------------------------------------------------------------------------------

/** A name / value / demo table over some tokens; ``utility`` names the class a view writes for one, if any. */
function tokenTable(
  tokens: readonly DeclaredToken[],
  demo: (token: DeclaredToken) => m.Children,
  utility: (token: DeclaredToken) => string | null = () => null,
): m.Vnode {
  return m(
    "div",
    { class: "token-table grid grid-cols-[minmax(180px,auto)_minmax(96px,auto)_1fr] items-center gap-x-6 gap-y-3" },
    tokens.flatMap((token) => {
      const name = utility(token);
      return [
        m("div", [caption(`--${token.name}`), name === null ? null : subCaption(name), noteLine(token)]),
        m("div", valueCaptions(token.name, token.value)),
        m("div", { id: `token-${token.name}`, class: "min-w-0 type-body text-content" }, demo(token)),
      ];
    }),
  );
}

/** A type role's sample in its own size, line height and weight, for the ``--text-<role>`` row of the role table. */
function roleTokenDemo(token: DeclaredToken): m.Children {
  if (!token.name.startsWith("text-") || token.name.includes("--")) return null;
  const variable = `var(--${token.name})`;
  return m(
    "span",
    {
      style: {
        fontSize: variable,
        lineHeight: `var(--${token.name}--line-height)`,
        fontWeight: `var(--${token.name}--font-weight)`,
      },
    },
    "The quick brown fox",
  );
}

/** One row of the type table: the role drawn on the left; its utility, size and weight, use and tokens on the right. */
function typeRow(utility: string, sample: m.Vnode, spec: string, use: string, variables: readonly string[]): m.Vnode {
  return m("tr", { id: `role-${utility}`, class: "role-sample border-t border-border-subtle" }, [
    m("td", { class: "py-3 pr-6 align-top" }, sample),
    m("td", { class: "py-3 align-top" }, [
      m("code", { class: "type-caption type-literal font-medium text-content select-all" }, utility),
      m("p", { class: "type-caption text-content-subtle" }, `${spec} · ${use}`),
      m(
        "p",
        { class: "type-caption text-content-subtlest" },
        variables.map((name, index) => [
          index === 0 ? null : ", ",
          m("code", { class: "type-literal whitespace-nowrap select-all" }, name),
        ]),
      ),
    ]),
  ]);
}

function typeSection(tokens: DesignTokens): CatalogSection {
  const faces = sectionTokens(tokens, "Type");
  const roles = sectionTokens(tokens, "Type roles");
  return {
    id: "type",
    toc: "Type",
    title: "Type roles",
    desc: [
      "The roles and literal, one utility each, bundling face, size, weight and line height. Color is separate: " +
        "compose a role with a text color, as in ",
      code("type-caption text-content-subtle"),
      ". Each role is three tokens, ",
      code("--text-body"),
      ", ",
      code("--text-body--line-height"),
      " and ",
      code("--text-body--font-weight"),
      "; the line height is the size times 1.4 for reading or 1.2 tight, in whole pixels. Weights are regular, " +
        "medium and bold; there is no letter-spacing, and section headers are in sentence case.",
    ],
    body: () => [
      m("table", { class: "role-table w-full border-collapse text-left" }, [
        m(
          "thead",
          m("tr", [
            m("th", { class: "w-1/2 pb-1 pr-6 type-label text-content-subtlest" }, "Sample"),
            m("th", { class: "pb-1 type-label text-content-subtlest" }, "Role"),
          ]),
        ),
        m("tbody", [
          ...TYPE_ROLES.map((role) =>
            typeRow(role.utility, m("p", { class: role.className }, role.sample), role.spec, role.use, [
              `--text-${role.utility.slice("type-".length)}`,
              `--text-${role.utility.slice("type-".length)}--line-height`,
              `--text-${role.utility.slice("type-".length)}--font-weight`,
            ]),
          ),
          typeRow(
            "type-literal",
            m("p", { class: "type-body text-content" }, [
              "Open ",
              m("code", { class: "type-literal" }, "data/reports/q4.md"),
              " or press ",
              m("code", { class: "type-literal" }, "Ctrl+K"),
              ".",
            ]),
            "mono, at the size of its text",
            "keys, paths, URLs, IDs, code",
            ["--font-mono"],
          ),
        ]),
      ]),
      m("h4", { class: "mt-8 mb-2 type-label text-content-subtlest" }, "Faces and weights"),
      tokenTable(faces, (token) => {
        if (token.name.startsWith("font-weight-")) {
          return m("span", { style: { fontWeight: `var(--${token.name})` } }, "The quick brown fox");
        }
        if (token.name.startsWith("font-")) {
          return m("span", { style: { fontFamily: `var(--${token.name})` } }, "The quick brown fox, 0123");
        }
        return null;
      }),
      m("h4", { class: "mt-8 mb-2 type-label text-content-subtlest" }, "Role tokens"),
      tokenTable(roles, roleTokenDemo, (token) =>
        token.name.includes("--") ? null : `type-${token.name.slice("text-".length)}`,
      ),
    ],
  };
}

// ---- Scales --------------------------------------------------------------------------------------------------

function spacingSection(tokens: DesignTokens): CatalogSection {
  return {
    id: "spacing",
    toc: "Spacing",
    title: "Spacing",
    desc: [
      "Any step on the 4px grid (",
      code("--space-unit"),
      ", ",
      code(valueIn(sectionTokens(tokens, "Spacing"), "space-unit")),
      "): ",
      code("p-3"),
      " is 12px, ",
      code("gap-4"),
      " 16px. A half-step (",
      code("p-1.5"),
      ", ",
      code("px-2.5"),
      ") where alignment needs one; quarter steps are off the grid.",
    ],
    body: () =>
      m(
        "div",
        { class: "grid grid-cols-[64px_56px_1fr] items-center gap-x-4 gap-y-2" },
        SPACING_STEPS.flatMap((step) => [
          caption(`p-${step}`),
          subCaption(`${step * 4}px`),
          m("div", {
            id: `spacing-${step}`,
            class: "h-3 rounded-sm bg-surface-primary-bold",
            style: { width: `calc(var(--spacing) * ${step})` },
          }),
        ]),
      ),
  };
}

function isIconSize(token: DeclaredToken): boolean {
  return token.name === "icon" || token.name.startsWith("icon-");
}

/** The utility for a size token: ``size-icon``, ``max-w-message-column``, ``min-h-control-touch``, ``h-control-md``. */
function sizeUtility(token: DeclaredToken): string {
  if (isIconSize(token)) return `size-${token.name}`;
  if (token.name === "control-touch") return `min-h-${token.name}`;
  if (token.name.startsWith("width-")) return `max-w-${token.name.slice("width-".length)}`;
  return `h-${token.name}`;
}

function sizeDemo(token: DeclaredToken): m.Children {
  const length = `var(--${token.name})`;
  if (isIconSize(token)) {
    return m("div", { class: "rounded-sm bg-surface-primary-bold", style: { width: length, height: length } });
  }
  if (token.name.startsWith("width-")) {
    return m("div", { class: "h-2 max-w-full rounded-sm bg-content-subtlest", style: { width: length } });
  }
  return m("div", {
    class: "w-32 rounded-lg border border-border bg-surface-raised",
    style: { height: length },
  });
}

function sizesSection(tokens: DesignTokens): CatalogSection {
  return {
    id: "sizes",
    toc: "Sizes",
    title: "Sizes",
    desc: [
      "Few sizes, named by size: a value outside them is a bug. ",
      code("h-control-md"),
      " for buttons, fields, dropdowns, title bars and taskbar entries; ",
      code("h-control-row"),
      " for menu rows and dropdown options; ",
      code("min-h-control-touch"),
      " for every target in touch mode. Icons come in two sizes: ",
      code("size-icon"),
      " for every interface icon, ",
      code("size-icon-lg"),
      " for the few larger ones.",
    ],
    body: () => tokenTable(sectionTokens(tokens, "Sizes"), sizeDemo, sizeUtility),
  };
}

function radiusSection(tokens: DesignTokens): CatalogSection {
  return {
    id: "radius",
    toc: "Corner radius",
    title: "Corner radius",
    desc: [
      "Radii by size, a control's stepping down with its height: ",
      code("rounded-sm"),
      " badges and 20px controls, ",
      code("rounded-md"),
      " rows, thumbnails, tooltips, segments and 28px controls, ",
      code("rounded-lg"),
      " controls, windows, menu rows, toasts and banners, ",
      code("rounded-xl"),
      " cards, menus and dialogs, ",
      code("rounded-squircle"),
      " app icons.",
    ],
    body: () =>
      m(
        "div",
        { class: "flex flex-wrap items-start gap-6" },
        sectionTokens(tokens, "Shape").map((token) =>
          m("div", { id: `token-${token.name}`, class: "flex w-24 flex-col items-center gap-1.5 text-center" }, [
            m("div", {
              class: "size-16 border border-border bg-surface-sunken",
              style: { borderRadius: `var(--${token.name})` },
            }),
            caption(`rounded-${token.name.slice("radius-".length)}`),
            subCaption(`--${token.name}`),
            valueCaptions(token.name, token.value),
          ]),
        ),
      ),
  };
}

function elevationSection(tokens: DesignTokens): CatalogSection {
  return {
    id: "elevation",
    toc: "Elevation",
    title: "Elevation",
    desc: [
      code("shadow-raised"),
      " for things you press and cards; ",
      code("shadow-overlay"),
      " for everything above the page: menus, dialogs, popovers, windows; ",
      code("drop-shadow-legible"),
      " for content over imagery.",
    ],
    body: () =>
      m(
        "div",
        { class: "flex flex-wrap gap-8 rounded-xl bg-surface-sunken p-6" },
        sectionTokens(tokens, "Elevation").map((token) => {
          const isDropShadow = token.value.startsWith("drop-shadow");
          const name = token.name.slice("shadow-".length);
          return m("div", { id: `token-${token.name}`, class: "flex max-w-64 flex-col gap-2" }, [
            isDropShadow
              ? m(
                  "div",
                  { class: "flex h-20 w-40 items-center justify-center rounded-lg bg-surface-accent-bold" },
                  m(
                    "span",
                    { class: "type-title text-content-inverse", style: { filter: `var(--${token.name})` } },
                    "Over a picture",
                  ),
                )
              : m("div", {
                  class: "h-20 w-40 rounded-lg bg-surface-raised",
                  style: { boxShadow: `var(--${token.name})` },
                }),
            caption(isDropShadow ? `drop-shadow-${name}` : `shadow-${name}`),
            subCaption(`--${token.name}`),
            valueCaptions(token.name, token.value),
          ]);
        }),
      ),
  };
}

function focusSection(tokens: DesignTokens): CatalogSection {
  // Drawn always (the ring as it shows on focus), beside the real thing, which shows it only on keyboard focus.
  const placements: readonly { utility: string; drawn: string; demo: (extra: string) => m.Children; use: string }[] = [
    {
      utility: "focus-ring-edge",
      drawn: "outline-2 -outline-offset-1 outline-border-focused",
      use: "anything with its own border (secondary buttons, fields, dropdowns): the ring replaces the edge",
      demo: (extra) => m(Button, { extra }, "Secondary"),
    },
    {
      utility: "focus-ring-gap",
      drawn: "outline-2 outline-offset-2 outline-border-focused",
      use: "anything filled or bare (primary and ghost buttons, taskbar entries): 2px clear of it",
      demo: (extra) => m(Button, { variant: "primary", extra }, "Primary"),
    },
    {
      utility: "focus-ring-inside",
      drawn: "outline-2 -outline-offset-2 outline-border-focused",
      use: "rows and segments: inside the row",
      demo: (extra) =>
        m(
          "button",
          {
            type: "button",
            class: `flex h-control-row w-48 items-center rounded-lg px-2 type-body text-content hover:bg-neutral-hover active:bg-neutral-pressed ${extra}`,
          },
          "A menu row",
        ),
    },
  ];
  return {
    id: "focus",
    toc: "Focus",
    title: "Focus",
    desc: [
      "A 2px ring in ",
      code("border-border-selected"),
      " (the primary, never lighter than L 0.6), red on an invalid field. It never sits flush against another " +
        "color: pick the placement by what the thing is. The first of each pair draws the ring always; press Tab to " +
        "reach the second.",
    ],
    body: () => [
      placements.map((placement) =>
        demoRow(placement.utility, [
          m("div", { id: `focus-${placement.utility}`, class: "flex items-center gap-4" }, [
            placement.demo(placement.drawn),
            placement.demo(placement.utility),
          ]),
          m("span", { class: "type-caption text-content-subtle" }, placement.use),
        ]),
      ),
      demoRow("An invalid field", [
        m(
          "div",
          { class: "w-64" },
          m("input", {
            ...FIELD_PART,
            id: "focus-invalid",
            class: inputClass(),
            value: "not an address",
            "aria-invalid": "true",
            "aria-label": "An invalid field",
          }),
        ),
        m("span", { class: "type-caption text-content-subtle" }, "Its edge and its ring are the danger color."),
      ]),
      m("h4", { class: "mt-6 mb-2 type-label text-content-subtlest" }, "Tokens"),
      tokenTable(sectionTokens(tokens, "Focus"), () => null),
    ],
  };
}

function opacitySection(tokens: DesignTokens): CatalogSection {
  return {
    id: "states",
    toc: "Disabled and dimmed",
    title: "Disabled and dimmed",
    desc: [
      code("opacity-disabled"),
      " for a control that does nothing now; ",
      code("opacity-dimmed"),
      " for something that works but isn't the active one (an unfocused window's icon, a stopped chat). These are " +
        "the only two opacities.",
    ],
    body: () =>
      tokenTable(
        sectionTokens(tokens, "States"),
        (token) =>
          m("div", { class: "flex items-center gap-3", style: { opacity: `var(--${token.name})` } }, [
            m(Button, { variant: "primary" }, "Primary"),
            m(Button, {}, "Secondary"),
          ]),
        (token) => `opacity-${token.name.slice("opacity-".length)}`,
      ),
  };
}

function motionSection(tokens: DesignTokens): CatalogSection {
  const motion = sectionTokens(tokens, "Motion");
  const track = (token: DeclaredToken, style: Record<string, string>): m.Vnode =>
    m("div", { id: `token-${token.name}`, class: "group flex items-center gap-4" }, [
      m("div", { class: "w-48" }, [
        caption(token.name),
        subCaption(`--${token.name}`),
        valueCaptions(token.name, token.value),
        noteLine(token),
      ]),
      m(
        "div",
        { class: "relative h-6 w-64 rounded-full bg-surface-sunken" },
        m("div", {
          class:
            "absolute top-1 left-1 size-4 rounded-full bg-surface-primary-bold transition-transform group-hover:translate-x-[232px]",
          style,
        }),
      ),
    ]);
  return {
    id: "motion",
    toc: "Motion",
    title: "Motion",
    desc: [
      code("duration-fast"),
      " a press, ",
      code("duration-base"),
      " hover and color, ",
      code("duration-slow"),
      " appearing, leaving and moving, ",
      code("duration-gesture"),
      " a deliberate gesture; ",
      code("ease-out"),
      ", and ",
      code("ease-emphasized"),
      " for things that travel across the screen. Hover a track to play it.",
    ],
    body: () =>
      m("div", { class: "flex flex-col gap-3" }, [
        motion
          .filter((token) => token.name.startsWith("duration-"))
          .map((token) =>
            track(token, { transitionDuration: `var(--${token.name})`, transitionTimingFunction: "var(--ease-out)" }),
          ),
        motion
          .filter((token) => token.name.startsWith("ease-"))
          .map((token) =>
            track(token, {
              transitionDuration: "var(--duration-gesture)",
              transitionTimingFunction: `var(--${token.name})`,
            }),
          ),
      ]),
  };
}

function layersSection(tokens: DesignTokens): CatalogSection {
  return {
    id: "layers",
    toc: "Layers",
    title: "Layers",
    desc: [
      "The named stacking layers: ",
      code("z-floating"),
      " above the windows, ",
      code("z-overlay"),
      " modals and toasts, ",
      code("z-popover"),
      " menus and dropdowns above them, ",
      code("z-tooltip"),
      " over everything. Inside a component, small local numbers (1, 2, 3).",
    ],
    body: () =>
      tokenTable(
        sectionTokens(tokens, "Layers"),
        () => null,
        (token) => `z-${token.name.slice("layer-".length)}`,
      ),
  };
}

/** A table for each section of ``tokens.css`` no section above draws, so a new kind of token still shows. */
function otherTokensSection(tokens: DesignTokens): CatalogSection | null {
  const others = tokens.sections.filter((section) => !SHOWN_SECTIONS.some((label) => section.label.startsWith(label)));
  if (others.length === 0) return null;
  return {
    id: "other-tokens",
    toc: "Other tokens",
    title: "Other tokens",
    desc: "Tokens of a kind this page has no drawing for yet, as tokens.css declares them.",
    body: () =>
      others.map((section) => [
        m("h4", { class: "mt-4 mb-2 type-label text-content-subtlest" }, section.label),
        tokenTable(section.tokens, () => null),
      ]),
  };
}

function iconsSection(): CatalogSection {
  const sizes: readonly IconSize[] = [12, 14, 16, 20];
  const special: readonly [string, string][] = [
    ["stopIcon", stopIcon(16)],
    ["warningIcon", warningIcon(20)],
    ["alertDotIcon", alertDotIcon(14, "text-content-danger")],
    ["spinnerIcon", spinnerIcon(16)],
    ["statusDoneIcon", statusDoneIcon()],
    ["statusRingIcon", statusRingIcon()],
    ["statusPendingIcon", statusPendingIcon()],
  ];
  return {
    id: "icons",
    toc: "Icons",
    title: "Icons",
    desc: [
      "One outline set on a 24px grid with a 2px stroke, drawn in ",
      code("currentColor"),
      " by ",
      code("icon(name, { size })"),
      ", whose size is one of four: 12 a checkbox's tick, 14 chevrons and title-bar controls, 16 menu rows and icon " +
        "buttons, 20 the launcher's plus. Plus the filled and status glyphs that have builders of their own.",
    ],
    body: () => [
      demoRow(
        "The scale",
        sizes.map((size) =>
          m("div", { id: `icon-size-${size}`, class: "flex items-center gap-2 text-content" }, [
            m.trust(icon("settings", { size })),
            caption(`${size}`),
          ]),
        ),
      ),
      m(
        "div",
        { class: "mt-4 grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-x-4 gap-y-3" },
        ICON_NAMES.map((name) =>
          m("div", { id: `icon-${name}`, class: "icon-tile flex items-center gap-2.5 text-content" }, [
            m.trust(icon(name, { size: 20 })),
            caption(name),
          ]),
        ),
      ),
      m("h4", { class: "mt-6 mb-2 type-label text-content-subtlest" }, "Glyphs with their own builders"),
      m(
        "div",
        { class: "grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-x-4 gap-y-3" },
        special.map(([name, markup]) =>
          m("div", { id: `icon-${name}`, class: "icon-tile flex items-center gap-2.5 text-content" }, [
            m.trust(markup),
            caption(name),
          ]),
        ),
      ),
    ],
  };
}

export function foundationsGroup(tokens: DesignTokens, preview: ColorPreview): CatalogGroup {
  const other = otherTokensSection(tokens);
  return {
    id: "foundations",
    label: "Foundations",
    description: "The tokens every surface is built from, read live from tokens.css, and the icon set.",
    sections: [
      colorsSection(tokens, preview),
      familiesSection(tokens, preview),
      statesSection(tokens),
      typeSection(tokens),
      spacingSection(tokens),
      sizesSection(tokens),
      radiusSection(tokens),
      elevationSection(tokens),
      focusSection(tokens),
      opacitySection(tokens),
      motionSection(tokens),
      layersSection(tokens),
      ...(other === null ? [] : [other]),
      iconsSection(),
    ],
  };
}
