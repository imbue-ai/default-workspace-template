// Lists the classes an app's sources use that its stylesheet generates nothing for: a utility off the design system
// (text-sm, bg-gray-100, rounded-2xl) or a typo. Tailwind drops such a class silently, so the element just loses the
// style. Run from system/: node libs/workspace_ui/scripts/unknown_classes.mjs apps/<app>/frontend/src/style.css
// Prints one "<class>\t<file>:<line>" per use inside a string literal; exits 1 when there are any. The template's CI
// runs it over every app (.github/workflows/ci.yml, "Check the design system").
import fs from "node:fs";
import path from "node:path";
import { __unstable__loadDesignSystem } from "@tailwindcss/node";
import { Scanner } from "@tailwindcss/oxide";

const UTILITY_PREFIX =
  /^(?:[\w-]+:)*!?-?(text|bg|border|outline|ring|fill|stroke|divide|rounded|shadow|font|leading|tracking|h|w|min-h|min-w|max-h|max-w|size|p[xytrblse]?|m[xytrblse]?|gap(?:-[xy])?|space-[xy]|inset(?:-[xy])?|top|left|right|bottom|z|opacity|duration|ease|delay|drop-shadow|blur|backdrop-blur|translate-[xy]|scale|type|focus-ring|decoration|underline-offset|placeholder|caret|from|to|via|grid-cols|col-span|basis|flex|order|line-clamp|indent)-/;

async function main() {
  const [cssPath] = process.argv.slice(2);
  const css = fs.readFileSync(cssPath, "utf8");
  const base = path.dirname(path.resolve(cssPath));
  const ds = await __unstable__loadDesignSystem(css, { base });
  const roots = [base, path.resolve("libs/workspace_ui/src")];
  const scanner = new Scanner({
    sources: roots.map((r) => ({ base: r, pattern: "**/*.ts", negated: false })),
  });
  const candidates = scanner.scan().filter((c) => UTILITY_PREFIX.test(c));
  const results = ds.candidatesToCss(candidates);
  const allowlist = JSON.parse(fs.readFileSync(path.resolve("libs/workspace_ui/design-allowlist.json"), "utf8"));
  const notClasses = new Set(allowlist.notClasses?.words ?? []);
  const unknown = new Set(candidates.filter((c, i) => results[i] === null && !notClasses.has(c)));
  const files = scanner.files.filter((f) => f.endsWith(".ts") && !f.endsWith(".test.ts"));
  let count = 0;
  for (const file of files) {
    const lines = fs.readFileSync(file, "utf8").split("\n");
    lines.forEach((line, i) => {
      if (/^\s*(\/\/|\/?\*)/.test(line)) return;
      // A quoted object key ("stroke-width": 2) is an attribute name, not a class.
      const quoted = [...line.matchAll(/(?:"([^"]*)"|'([^']*)'|`([^`]*)`)(?!\s*:)/g)]
        .map((m) => m[1] ?? m[2] ?? m[3])
        .join(" ");
      for (const word of quoted.split(/\s+/)) {
        if (unknown.has(word)) {
          console.log(`${word}\t${path.relative(process.cwd(), file)}:${i + 1}`);
          count++;
        }
      }
    });
  }
  process.exit(count ? 1 : 0);
}
await main();
