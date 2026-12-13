import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";
import { configDefaults } from "vitest/config";
import path from "path";
import { themeBoot } from "@imbue/workspace-ui/src/themes/themeBoot";
import { pdfRuntimeAssets } from "./src/pdf/runtimeAssets";
import { VITEST_NODE_FLAGS } from "@imbue/workspace-ui/src/testing/nodeFlags";

// A minified bundle drops a package's own licence header unless it is a `/*!` comment, as DOMPurify's is, so a
// frame's bundle holding PDF.js or marked carries that package's notice here.
const LICENCE_BANNERS: Readonly<Record<string, string>> = {
  "pdfjs-dist":
    "/*! PDF.js, Copyright Mozilla Foundation, licensed under the Apache License, Version 2.0 " +
    "(http://www.apache.org/licenses/LICENSE-2.0); its licence ships with this build at pdfjs/LICENSE. */",
  marked:
    "/*! marked, a markdown parser (https://github.com/markedjs/marked). Copyright (c) 2018+, MarkedJS; " +
    "Copyright (c) 2011-2018, Christopher Jeffrey. Licensed under the MIT License. */",
};

/** The licence notices of the packages a frame's bundle holds. */
function frameBundleBanner(chunk: { moduleIds: readonly string[] }): string {
  return Object.entries(LICENCE_BANNERS)
    .filter(([name]) => chunk.moduleIds.some((id) => id.includes(`/node_modules/${name}/`)))
    .map(([, banner]) => banner)
    .join("\n");
}

export default defineConfig({
  test: {
    exclude: [...configDefaults.exclude, "dist/**"],
    execArgv: VITEST_NODE_FLAGS,
  },
  // themeBoot wears the theme this origin last wore before the first paint (workspace-themes plan section 5.3).
  plugins: [tailwindcss(), themeBoot(), pdfRuntimeAssets()],
  // Each viewer frame's code, and PDF.js's worker, is imported as a worker (`?worker&url`): a self-contained classic
  // script, which a frame, having no origin, can run from a `blob:` URL. A classic script runs in sloppy mode unless
  // it opens with "use strict", which the bundler writes only when told to.
  worker: {
    format: "iife",
    rolldownOptions: { output: { banner: frameBundleBanner, strict: true } },
  },
  root: ".",
  resolve: {
    alias: {
      // The Imbue Studio embed contract -- the single sanctioned postMessage channel
      // between this UI and the embedding Imbue Studio chrome -- is fetched from the
      // mngr commit pyproject.toml pins (system/scripts/fetch_mngr_assets.sh, run
      // by the npm workspace root's prebuild) so both sides always ship from one source.
      // Types come from the library's src/embed-contract.d.ts; keep the two in sync.
      "@minds/embed-contract": path.resolve(
        __dirname,
        "../../../vendor/mngr-assets/apps/minds/imbue/minds/desktop_client/static/embed_contract.js",
      ),
    },
  },
  // Where the Files server (system/apps/files/src/files_app/server.py) serves the build. Its files are named by their
  // content, so the server lets a browser keep them; index.html, which names this build's, it serves afresh.
  base: "/__files/assets/",
  build: {
    outDir: path.resolve(__dirname, "../static"),
    emptyOutDir: true,
    assetsDir: "",
    // The pictures PDF.js's stylesheet draws with are inlined, since the PDF frame cannot fetch; any other file stays
    // a file.
    assetsInlineLimit: (file) => (file.includes("/pdfjs-dist/legacy/web/images/") ? true : undefined),
  },
});
