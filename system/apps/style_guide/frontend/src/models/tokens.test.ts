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

  it("groups the roles by their first word, in the stylesheet's order", () => {
    expect(tokens.colorGroups.map((group) => group.label)).toEqual([
      "Primary",
      "Accent",
      "Success",
      "Warning",
      "Danger",
      "Neutral",
      "Surface",
      "Content",
      "Inverse",
      "Border",
      "Fill",
      "Scrim",
    ]);
    expect(tokens.colorGroups.find((group) => group.label === "Border")?.colors.map((color) => color.name)).toEqual([
      "border-subtle",
      "border-default",
      "border-strong",
      "border-selected",
    ]);
  });

  it("keeps each role's value as written and the comment that says what it is for", () => {
    const byName = new Map(roles.map((color) => [color.name, color]));
    expect(byName.get("primary-surface")?.value).toBe("var(--key-primary)");
    expect(byName.get("surface-page")?.value).toBe("var(--neutral-1)");
    expect(byName.get("accent-tint-surface")?.note).toBe("your chat bubble");
    expect(byName.get("primary-surface")?.note).toContain("the user's colour");
  });

  it("reads the six keys, and the twelve steps of each of the six families", () => {
    expect(tokensWithPrefix(tokens.keys, "key-").map((token) => token.name)).toContain("key-primary-l");
    expect(tokens.keys.filter((token) => /^key-[a-z]+$/.test(token.name)).map((token) => token.name)).toEqual([
      "key-neutral",
      "key-primary",
      "key-accent",
      "key-success",
      "key-warning",
      "key-danger",
    ]);
    expect(tokens.families.map((family) => family.name)).toEqual([
      "neutral",
      "primary",
      "accent",
      "success",
      "warning",
      "danger",
    ]);
    for (const family of tokens.families) {
      expect(family.steps.map((step) => step.name)).toEqual(
        Array.from({ length: 12 }, (_, index) => `${family.name}-${index + 1}`),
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
      "row",
      "touch",
      "icon-sm",
      "icon-md",
      "icon-lg",
      "icon-xl",
      "width-message-column",
    ]);
    expect(sectionTokens(tokens, "Shape").map((token) => token.value)).toEqual([
      "4px",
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
      --key-ink: #111;
      /* ---- Colour families: two steps */
      --ink-1: oklch(0.9 0 0);
      --ink-2: oklch(0.2 0 0);
      /* ---- Colour tokens (2). Each pair reads. ---- */
      /* ink: the one colour */
      --ink-surface: var(--ink-1);
      --_on-ink: var(--ink-2);
      --ink-content: var(--_on-ink);   /* text on it */
      --glow-surface: var(--ink-2);
      /* ---- States: computed */
      --_state-hover-ink: oklch(0.8 0 0);
      /* ---- Sparkle: a kind of token nobody draws yet ---- */
      --sparkle-amount: 3;
      /* ---- Sizes: heights */
      --row: 32px;
    }`;
  const tokens = readDesignTokens(css);

  it("puts a new role, a new family and a new section where they belong, with no list to edit", () => {
    expect(tokens.keys.map((token) => token.name)).toEqual(["key-ink"]);
    expect(tokens.families).toEqual([
      {
        name: "ink",
        steps: [
          { name: "ink-1", value: "oklch(0.9 0 0)", note: "" },
          { name: "ink-2", value: "oklch(0.2 0 0)", note: "" },
        ],
      },
    ]);
    expect(tokens.colorGroups).toEqual([
      {
        label: "Ink",
        colors: [
          { name: "ink-surface", value: "var(--ink-1)", note: "ink: the one colour" },
          { name: "ink-content", value: "var(--_on-ink)", note: "text on it" },
        ],
      },
      { label: "Glow", colors: [{ name: "glow-surface", value: "var(--ink-2)", note: "" }] },
    ]);
    expect(tokens.states).toEqual([
      { name: "_state-hover-ink", value: "oklch(0.8 0 0)", note: "", family: "ink", state: "hover" },
    ]);
    expect(tokens.sections).toEqual([
      { label: "Sparkle", tokens: [{ name: "sparkle-amount", value: "3", note: "" }] },
      { label: "Sizes", tokens: [{ name: "row", value: "32px", note: "" }] },
    ]);
  });
});
