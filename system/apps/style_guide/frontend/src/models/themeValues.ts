/**
 * What the worn theme sets a token to, read from the theme's own stylesheets (the bundle the theme client links,
 * marked `data-workspace-theme`, and the files it imports). A token the theme leaves alone answers null, so the
 * catalog marks a value as the theme's only when the theme sets it.
 */

import { THEME_LINK_ATTRIBUTE } from "@imbue/workspace-ui/src/themes/themeClient";

/** The stylesheets a theme brought, in the page's order. Read from the document's short list of sheets rather than by
 *  a selector over the whole page, since every caption of a redraw asks. */
function themeSheets(doc: Document): CSSStyleSheet[] {
  return Array.from(doc.styleSheets).filter((sheet) => {
    const owner = sheet.ownerNode;
    return owner instanceof Element && owner.hasAttribute(THEME_LINK_ATTRIBUTE);
  });
}

/** The `:root` declarations of ``sheets`` and the files they import, later files winning. */
function themeRootValues(sheets: readonly CSSStyleSheet[]): Map<string, string> {
  const values = new Map<string, string>();
  const visit = (sheet: CSSStyleSheet): void => {
    let rules: CSSRuleList;
    try {
      rules = sheet.cssRules;
    } catch {
      return;
    }
    for (const rule of Array.from(rules)) {
      if (rule instanceof CSSImportRule) {
        if (rule.styleSheet !== null) visit(rule.styleSheet);
      } else if (
        rule instanceof CSSStyleRule &&
        rule.selectorText.split(",").some((part) => part.trim() === ":root")
      ) {
        for (const property of Array.from(rule.style)) {
          if (property.startsWith("--")) values.set(property.slice(2), rule.style.getPropertyValue(property).trim());
        }
      }
    }
  };
  for (const sheet of sheets) visit(sheet);
  return values;
}

/** The last walk, kept while the same theme stylesheets are on the page. */
let cached: { sheets: readonly CSSStyleSheet[]; values: Map<string, string> } | null = null;

function isSameSheets(left: readonly CSSStyleSheet[], right: readonly CSSStyleSheet[]): boolean {
  return left.length === right.length && left.every((sheet, index) => sheet === right[index]);
}

/** The worn theme's value for the token `name`, or null when the theme does not set it (or none is worn). */
export function themeValue(name: string, doc: Document = document): string | null {
  const sheets = themeSheets(doc);
  if (cached === null || !isSameSheets(cached.sheets, sheets)) cached = { sheets, values: themeRootValues(sheets) };
  return cached.values.get(name) ?? null;
}
