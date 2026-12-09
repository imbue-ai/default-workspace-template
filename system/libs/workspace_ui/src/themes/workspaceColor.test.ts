import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import { KEY_NAMES, applyPrimary, contrast, keyProperties, readablePrimary } from "./workspaceColor";

interface GoldenKey {
  readonly hex: string;
  readonly L: number;
  readonly C: number;
  readonly h: number;
}

interface GoldenPick {
  readonly moved: boolean;
  readonly keys: Readonly<Record<string, GoldenKey>>;
  readonly properties: Readonly<Record<string, string>>;
}

// The keys the design spec's own color.js computes (workspace_themes/testdata/generate_workspace_color_golden.mjs),
// which the server's Python port is checked against too.
const GOLDEN = JSON.parse(
  readFileSync(
    new URL("../../../workspace_themes/src/workspace_themes/testdata/workspace_color_golden.json", import.meta.url),
    "utf-8",
  ),
) as Readonly<Record<string, GoldenPick>>;

describe("the workspace colour's recipe", () => {
  it.each(Object.keys(GOLDEN))("computes what color.js computes for %s", (pick) => {
    const golden = GOLDEN[pick];
    const { keys, moved, properties } = keyProperties(pick);

    expect(moved).toBe(golden.moved);
    for (const name of KEY_NAMES) {
      expect(keys[name].hex).toBe(golden.keys[name].hex);
      expect(keys[name].L).toBeCloseTo(golden.keys[name].L, 4);
      expect(keys[name].C).toBeCloseTo(golden.keys[name].C, 4);
      expect(keys[name].h).toBeCloseTo(golden.keys[name].h, 4);
    }
    expect(Object.fromEntries(properties)).toEqual(golden.properties);
  });

  it("sets the keys on an element as custom properties", () => {
    const set: Record<string, string> = {};
    const root = { style: { setProperty: (name: string, value: string) => (set[name] = value) } };

    const { moved } = applyPrimary(root as unknown as ElementCSSInlineStyle, "#0b292b");

    expect(moved).toBe(false);
    expect(set).toEqual(GOLDEN["#0b292b"].properties);
  });

  it("moves a pick whose own text would not read to a lightness where it does", () => {
    const { primary, moved } = readablePrimary("#9fbbd3");

    expect(moved).toBe(false);
    expect(readablePrimary("#e07a5f").moved).toBe(true);
    expect(Math.max(contrast(primary.hex, "#ffffff"), contrast(primary.hex, "#000000"))).toBeGreaterThanOrEqual(4.5);
  });
});
