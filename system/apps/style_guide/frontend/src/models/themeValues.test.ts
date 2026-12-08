// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { themeValue } from "./themeValues";

// The test document itself: jsdom parses the stylesheets only of a document with a window.
function addStyle(css: string, isTheme: boolean): void {
  const element = document.createElement("style");
  if (isTheme) element.setAttribute("data-workspace-theme", "");
  element.textContent = css;
  document.head.appendChild(element);
}

afterEach(() => {
  for (const element of Array.from(document.head.querySelectorAll("style"))) element.remove();
});

describe("themeValue", () => {
  it("answers null for every token when no theme is worn, whatever the page itself declares", () => {
    addStyle(":root { --color-surface-primary-bold: #2f6b4f; --color-surface-sunken: #0000000d; }", false);
    expect(themeValue("color-surface-primary-bold")).toBeNull();
    expect(themeValue("color-surface-sunken")).toBeNull();
  });

  it("answers the theme's :root value for a token it sets, and null for one it leaves alone", () => {
    addStyle(":root { --color-surface-primary-bold: #2f6b4f; --color-surface: #fafaf8; }", false);
    addStyle(
      ':root { --color-surface-primary-bold: #000080; } [data-part="button"] { --color-surface: #ffffff; }',
      true,
    );
    expect(themeValue("color-surface-primary-bold")).toBe("#000080");
    // A token a theme sets only inside a part is that part's, not the page's.
    expect(themeValue("color-surface")).toBeNull();
  });

  it("follows a change of theme on the same page, the later stylesheet winning", () => {
    addStyle(":root { --color-surface-primary-bold: #000080; }", true);
    expect(themeValue("color-surface-primary-bold")).toBe("#000080");
    addStyle(":root { --color-surface-primary-bold: #000000; }", true);
    expect(themeValue("color-surface-primary-bold")).toBe("#000000");
  });
});
