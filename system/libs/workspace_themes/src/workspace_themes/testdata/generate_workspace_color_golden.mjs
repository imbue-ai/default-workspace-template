// Regenerates workspace_color_golden.json: the keys the design spec's own color.js computes for a spread of picked
// colours, which workspace_color_test.py (the Python port) and workspaceColor.test.ts (the TypeScript port) must match.
//
// color.mjs beside this script is design-spec/color.js from the studio-design-system repository, copied verbatim
// (as of commit 9351169, the 2026-12-07 changes). When the recipe changes, copy the new color.js over it, run
//   node system/libs/workspace_themes/src/workspace_themes/testdata/generate_workspace_color_golden.mjs
// from the repo root, port the change to both ports, and bump RECIPE_VERSION in workspace_color.py.

import { writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { applyPrimary, readablePrimary } from "./color.mjs";

const PICKS = [
  // Imbue's own Courage, and colours already readable at their own lightness.
  "#492222",
  "#0b292b",
  "#3c3d06",
  "#6b5bd6",
  "#c2272f",
  // Saturated.
  "#ff0000",
  "#00ff00",
  "#0000ff",
  "#ff00ff",
  "#ffcc00",
  // Pale.
  "#f5f0e6",
  "#ffe4e1",
  "#e0f7fa",
  // Greys.
  "#808080",
  "#777777",
  "#cccccc",
  // Near black and near white, and the ends themselves.
  "#050505",
  "#000000",
  "#fafafa",
  "#ffffff",
  // In the band between, where the text would not read: moved to the nearer readable lightness.
  "#7fb3d5",
  "#9fbbd3",
  "#e07a5f",
  "#8fbc8f",
  "#cecd0c",
  "#a0a0a0",
  // Navy and blues, whose accent would land in the warm band: the flip, and the nudge clear of it.
  "#1b2a4a",
  "#22336b",
  "#3a5a8c",
];

/** Records what applyPrimary sets, as a stand-in for an element's style. */
function recordingElement() {
  const properties = {};
  return { properties, style: { setProperty: (name, value) => (properties[name] = value) } };
}

const golden = {};
for (const pick of PICKS) {
  const element = recordingElement();
  const { keys, moved } = applyPrimary(element, pick);
  if (moved !== readablePrimary(pick).moved) throw new Error(`applyPrimary and readablePrimary disagree on ${pick}`);
  golden[pick] = {
    moved,
    keys: Object.fromEntries(
      Object.entries(keys).map(([name, key]) => [name, { hex: key.hex, L: key.L, C: key.C, h: key.h }]),
    ),
    properties: element.properties,
  };
}

const out = join(dirname(fileURLToPath(import.meta.url)), "workspace_color_golden.json");
writeFileSync(out, `${JSON.stringify(golden, null, 2)}\n`);
console.log(`Wrote ${PICKS.length} picks to ${out}`);
