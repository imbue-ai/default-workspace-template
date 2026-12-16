/**
 * Every utility in the shared class-string modules has to resolve to a real token.
 *
 * Tailwind v4 emits NOTHING for an unknown utility -- no build error, no lint error, no type
 * error. `hover:bg-fill-hover` against an undefined `--color-fill-hover` simply has no hover
 * state, and `type-helper` against a missing `@utility` silently takes the inherited size.
 * Nothing in review says so, and the surface just looks nearly-right.
 *
 * These modules are where that bites hardest: they hold long class strings far from the markup
 * that uses them, so a name that resolves to nothing is invisible at both ends.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import * as menuCss from "./modelProviderMenuStyles";
import * as signInCss from "./providerSignInStyles";
import * as usageCss from "./usageMeterStyles";

const STYLE_MODULES: Record<string, Record<string, unknown>> = {
  providerSignInStyles: signInCss,
  modelProviderMenuStyles: menuCss,
  usageMeterStyles: usageCss,
};

// The tokens are the shared library's: every colour a module names must be defined there.
const STYLE_SHEET = readFileSync(join(__dirname, "../../../../../libs/workspace_ui/src/base.css"), "utf8");

/** Every name the stylesheet defines in one of Tailwind's colour namespaces (`--color-*`, `--border-color-*`, ...),
 *  in any @theme block. */
function definedTokens(namespace: string): Set<string> {
  return new Set([...STYLE_SHEET.matchAll(new RegExp(`--${namespace}-([a-z0-9-]+)\\s*:`, "g"))].map((m) => m[1]));
}

/** The namespaces each utility prefix reads, besides the shared `--color-*`: the edges have names of their own
 *  (`border-border`, `outline-border-focused`). */
const EDGE_NAMESPACES: Readonly<Record<string, string>> = {
  border: "border-color",
  divide: "divide-color",
  outline: "outline-color",
  ring: "ring-color",
};

/** Whether `prefix-token` names a colour the stylesheet defines. */
function isDefinedColor(prefix: string, token: string): boolean {
  if (definedTokens("color").has(token)) return true;
  const edge = EDGE_NAMESPACES[prefix];
  return edge !== undefined && definedTokens(edge).has(token);
}

/** Every class name used across one module's exported class strings, variants stripped. */
function usedClasses(module: Record<string, unknown>): string[] {
  const used: string[] = [];
  for (const value of Object.values(module)) {
    if (typeof value !== "string") continue;
    for (const cls of value.split(/\s+/)) {
      // Strip variants ("hover:", "focus:") and any leading "-".
      used.push(cls.slice(cls.lastIndexOf(":") + 1));
    }
  }
  return used;
}

/** Every color utility used across one module, minus arbitrary values, as `[prefix, token]`. */
function usedColorTokens(module: Record<string, unknown>): Array<[string, string]> {
  const used = new Map<string, [string, string]>();
  for (const bare of usedClasses(module)) {
    const match = /^(text|bg|border|ring|from|to|decoration|outline|divide)-(.+)$/.exec(bare);
    if (match === null) continue;
    // `bg-primary/55` is the same token at an opacity; the suffix is not part of its name.
    const token = match[2].split("/")[0];
    // Arbitrary values carry their own color; sizes and styles are not colors at all.
    if (token.startsWith("[") || token.startsWith("(") || /^(\d|xs$|sm$|base$|lg$|xl$|\dxl$)/.test(token)) continue;
    if (
      [
        "left",
        "right",
        "center",
        "justify",
        "solid",
        "dashed",
        "none",
        "transparent",
        "current",
        "inherit",
        "clip",
        "ellipsis",
        "nowrap",
        "wrap",
        "balance",
        "pretty",
        // Border SIDES, which share the `border-` prefix but name an edge, not a colour.
        "t",
        "b",
        "l",
        "r",
        "x",
        "y",
        // `outline-offset-*` likewise: a distance under the `outline-` prefix.
        "offset-2",
      ].includes(token)
    )
      continue;
    used.set(`${match[1]}-${token}`, [match[1], token]);
  }
  return [...used.values()];
}

describe("the shared style modules", () => {
  for (const [name, module] of Object.entries(STYLE_MODULES)) {
    it(`uses only color tokens this app defines (${name})`, () => {
      const missing = usedColorTokens(module)
        .filter(
          // Tailwind ships its own palette (white, black, red-600, ...); only names that look
          // like OUR tokens need to be in our stylesheet.
          ([prefix, token]) =>
            !isDefinedColor(prefix, token) && !/^(white|black|transparent|current|[a-z]+-\d{2,3})$/.test(token),
        )
        .map(([prefix, token]) => `${prefix}-${token}`);
      expect(missing).toEqual([]);
    });

    it(`uses only type roles this app defines (${name})`, () => {
      const roles = new Set(usedClasses(module).filter((cls) => cls.startsWith("type-")));
      // The trailing brace matters: without it `type-helper` matches `type-helper-renamed`.
      const missing = [...roles].filter((role) => !STYLE_SHEET.includes(`@utility ${role} {`));
      expect(missing).toEqual([]);
    });

    it(`sets no letter-spacing, regular weight or capitals of its own (${name})`, () => {
      // The system has no letter-spacing, and section heads are in sentence case; the shared stylesheet generates
      // nothing for `tracking-*` or `font-normal`, so they would only look like they did something.
      const offSystem = usedClasses(module).filter((cls) =>
        /^(tracking-|font-normal$|uppercase$|normal-case$)/.test(cls),
      );
      expect(offSystem).toEqual([]);
    });
  }

  it("draws the usage indicators and links as the shared quiet button, the indicators with a 28px control's corner", () => {
    const classes = (value: string): string[] => value.split(/\s+/);
    for (const indicator of [usageCss.RING_BUTTON, usageCss.PLAN_BUTTON, menuCss.TRIGGER]) {
      expect(classes(indicator)).toEqual(expect.arrayContaining(["btn", "btn--quiet", "h-control-sm", "rounded-md"]));
      // One corner only: two radius utilities tie-break by their order in the bundle, not in the class.
      expect(classes(indicator).filter((cls) => /^rounded-/.test(cls))).toEqual(["rounded-md"]);
    }
    for (const link of [usageCss.BREAKDOWN_LINK, usageCss.PANEL_RAW_LINK, usageCss.RAW_SHOW_ALL]) {
      expect(classes(link)).toEqual(expect.arrayContaining(["btn", "btn--quiet"]));
    }
  });

  it("defines the elevation tokens the modules reach for", () => {
    for (const shadow of ["--shadow-raised", "--shadow-overlay"]) {
      expect(STYLE_SHEET, `${shadow} is missing`).toContain(shadow);
    }
  });
});
