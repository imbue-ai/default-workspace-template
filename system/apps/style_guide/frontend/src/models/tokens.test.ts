// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { TOKENS_CSS as tokensCss } from "../testing/tokensCss";
import { blockBody, readDesignTokens, sectionTokens, tokensWithPrefix } from "./tokens";

/** Every custom property ``:root`` declares between two marker comments of tokens.css. */
function declaredBetween(start: string, end: string): string[] {
  const root = blockBody(tokensCss, /:root\s*\{/);
  const body = root.slice(root.indexOf(start), root.indexOf(end));
  return Array.from(body.matchAll(/--([\w-]+)\s*:/g), (match) => match[1]);
}

describe("readDesignTokens over the shared tokens", () => {
  const tokens = readDesignTokens(tokensCss);
  const roles = tokens.colorGroups.flatMap((group) => group.colors);

  it("lists every colour role between the colour tokens and states markers exactly once, without recipe steps", () => {
    const declared = declaredBetween("---- Colour tokens", "---- States").filter((name) => !name.startsWith("_"));
    expect(declared.length).toBeGreaterThan(30);
    expect(roles.map((color) => color.name)).toEqual(declared);
    expect(roles.map((color) => color.name)).not.toContain("_on-primary");
  });

  it("groups the roles by the layer they paint, in the stylesheet's order", () => {
    expect(tokens.colorGroups.map((group) => group.label)).toEqual(["Surface", "Content", "Border", "Scrim"]);
    expect(tokens.colorGroups.find((group) => group.label === "Border")?.colors.map((color) => color.name)).toEqual([
      "color-border",
      "color-border-subtle",
      "color-border-strong",
      "color-border-selected",
      "color-border-focused",
      "color-border-danger",
    ]);
    expect(tokens.colorGroups.find((group) => group.label === "Content")?.colors.map((color) => color.name)).toContain(
      "color-content-on-primary",
    );
  });

  it("keeps each role's value as written and the comment that says what it is for", () => {
    const byName = new Map(roles.map((color) => [color.name, color]));
    expect(byName.get("color-surface-primary-bold")?.value).toBe("var(--color-key-primary)");
    expect(byName.get("color-surface")?.value).toBe("var(--color-neutral-1)");
    expect(byName.get("color-surface-accent")?.note).toContain("your chat bubble");
    expect(byName.get("color-surface-primary-bold")?.note).toContain("the user's colour");
  });

  it("reads the keys, and the twelve steps of each family", () => {
    expect(tokensWithPrefix(tokens.keys, "color-key-").map((token) => token.name)).toContain("color-key-primary-l");
    expect(tokens.keys.filter((token) => /^color-key-[a-z]+$/.test(token.name)).map((token) => token.name)).toEqual([
      "color-key-neutral",
      "color-key-primary",
      "color-key-accent",
      "color-key-success",
      "color-key-warning",
      "color-key-wallpaper",
      "color-key-danger",
    ]);
    expect(tokens.families.map((family) => family.name)).toEqual([
      "neutral",
      "primary",
      "accent",
      "success",
      "warning",
      "danger",
      "wallpaper",
    ]);
    for (const family of tokens.families) {
      expect(family.steps.map((step) => step.name)).toEqual(
        Array.from({ length: 12 }, (_, index) => `color-${family.name}-${index + 1}`),
      );
    }
  });

  it("reads the computed hover and pressed states of every family that has them", () => {
    const declared = declaredBetween("---- States: hover", "---- Type");
    expect(tokens.states.map((token) => token.name)).toEqual(declared);
    expect(tokens.states.find((token) => token.name === "_state-pressed-primary")).toMatchObject({
      family: "primary",
      state: "pressed",
    });
    expect(new Set(tokens.states.map((token) => token.family))).toEqual(
      new Set(["neutral", "primary", "accent", "success", "warning", "danger", "inverse"]),
    );
  });

  it("reads every scale into its section, and reads no colour there", () => {
    expect(tokens.sections.map((section) => section.label)).toEqual([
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
    ]);
    expect(sectionTokens(tokens, "Sizes").map((token) => token.name)).toEqual([
      "control-xs",
      "control-sm",
      "control-md",
      "control-row",
      "control-touch",
      "icon",
      "icon-lg",
      "width-message-column",
    ]);
    expect(sectionTokens(tokens, "Type roles").map((token) => token.name)).toContain(
      "text-caption-tight--line-height",
    );
    expect(sectionTokens(tokens, "Type").map((token) => token.name)).toEqual([
      "font-sans",
      "font-control",
      "font-mono",
      "font-weight-regular",
      "font-weight-medium",
      "font-weight-bold",
    ]);
    expect(sectionTokens(tokens, "Shape").map((token) => token.value)).toEqual([
      "6px",
      "8px",
      "12px",
      "16px",
      "9999px",
      "32%",
    ]);
    expect(sectionTokens(tokens, "States").map((token) => [token.name, token.value])).toEqual([
      ["opacity-disabled", "0.4"],
      ["opacity-dimmed", "0.7"],
    ]);
    expect(tokensWithPrefix(sectionTokens(tokens, "Motion"), "duration-").map((token) => token.value)).toEqual([
      "80ms",
      "120ms",
      "200ms",
      "300ms",
    ]);
    expect(sectionTokens(tokens, "Layers").map((token) => token.name)).toEqual([
      "layer-content",
      "layer-floating",
      "layer-overlay",
      "layer-toast",
      "layer-popover",
      "layer-tooltip",
    ]);
    const scaleNames = tokens.sections.flatMap((section) => section.tokens.map((token) => token.name));
    const colourNames = new Set([
      ...roles.map((color) => color.name),
      ...tokens.keys.map((token) => token.name),
      ...tokens.families.flatMap((family) => family.steps.map((step) => step.name)),
    ]);
    expect(scaleNames.filter((name) => colourNames.has(name) || name.startsWith("_"))).toEqual([]);
  });
});

describe("readDesignTokens over a small stylesheet", () => {
  const css = `
    :root {
      /* ---- Colour keys (set elsewhere) ---------- */
      --color-key-ink: #111;
      /* ---- Colour families: two steps */
      --color-ink-1: oklch(0.9 0 0);
      --color-ink-2: oklch(0.2 0 0);
      /* ---- Colour tokens (3), named layer first. Each pair reads. ---- */
      /* ink: the one colour */
      --color-surface-ink: var(--color-ink-1);
      --_on-ink: var(--color-ink-2);
      --color-content-on-ink: var(--_on-ink);   /* text on it */
      /* glow */
      --color-glow-ink: var(--color-ink-2); /* a soft light */
      /* ---- States: computed */
      --_state-hover-ink: oklch(0.8 0 0);
      /* ---- Sparkle: a kind of token nobody draws yet ---- */
      --sparkle-amount: 3;
      /* ---- Sizes: heights */
      --control-row: 32px;
    }`;
  const tokens = readDesignTokens(css);

  it("puts a new role, a new family and a new section where they belong, with no list to edit", () => {
    expect(tokens.keys.map((token) => token.name)).toEqual(["color-key-ink"]);
    expect(tokens.families).toEqual([
      {
        name: "ink",
        steps: [
          { name: "color-ink-1", value: "oklch(0.9 0 0)", note: "" },
          { name: "color-ink-2", value: "oklch(0.2 0 0)", note: "" },
        ],
      },
    ]);
    expect(tokens.colorGroups).toEqual([
      {
        label: "Surface",
        colors: [{ name: "color-surface-ink", value: "var(--color-ink-1)", note: "ink: the one colour" }],
      },
      {
        label: "Content",
        colors: [{ name: "color-content-on-ink", value: "var(--_on-ink)", note: "text on it" }],
      },
      { label: "Glow", colors: [{ name: "color-glow-ink", value: "var(--color-ink-2)", note: "a soft light" }] },
    ]);
    expect(tokens.states).toEqual([
      { name: "_state-hover-ink", value: "oklch(0.8 0 0)", note: "", family: "ink", state: "hover" },
    ]);
    expect(tokens.sections).toEqual([
      { label: "Sparkle", tokens: [{ name: "sparkle-amount", value: "3", note: "" }] },
      { label: "Sizes", tokens: [{ name: "control-row", value: "32px", note: "" }] },
    ]);
  });
});
