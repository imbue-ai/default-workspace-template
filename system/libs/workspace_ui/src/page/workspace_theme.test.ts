import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

function withoutComments(cssPath: URL): string {
  return readFileSync(cssPath, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
}

function tokenValues(css: string): Map<string, string> {
  const values = new Map<string, string>();
  for (const match of css.matchAll(/(--[a-z0-9_-]+)\s*:\s*([^;]+);/g)) {
    values.set(match[1], match[2].replace(/\s+/g, " ").trim());
  }
  return values;
}

const KIT = withoutComments(new URL("./workspace_theme.css", import.meta.url));
const COMPAT_BLOCK = KIT.match(/:root\s*\{([^}]*)\}/)?.[1] ?? "";

describe("the page kit's stylesheet", () => {
  it("reads the shared library's tokens and fonts instead of a copy of them", () => {
    expect(KIT).toContain('@import "../tokens.css";');
    expect(KIT).toContain('@import "../fonts.css";');
  });

  it("answers every contract-1 name with a contract-2 token, so a page written before still works", () => {
    const compat = tokenValues(COMPAT_BLOCK);
    const tokens = tokenValues(withoutComments(new URL("../tokens.css", import.meta.url)));

    expect(compat.size).toBeGreaterThan(50);
    for (const [name, value] of compat) {
      const read = value.match(/^var\((--[a-z0-9_-]+)\)$/)?.[1];
      if (read === undefined) {
        expect([name, value]).toEqual([name, expect.stringMatching(/^\d+px$/)]);
      } else {
        expect([name, tokens.has(read)]).toEqual([name, true]);
      }
    }
  });

  it("layers every rule but the imports and the contract-1 names, so a theme's rules beat them at any specificity", () => {
    const outsideTheLayer = KIT.replace(/@import [^;]+;/g, "")
      .replace(/:root\s*\{[^}]*\}/, "")
      .replace(/@layer workspace-page-kit\s*\{[\s\S]*\}\s*$/, "");

    expect(KIT).toContain("@layer workspace-page-kit {");
    expect(outsideTheLayer.trim()).toBe("");
  });
});
