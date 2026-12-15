import { defineConfig } from "vite";
import path from "path";

// The app contract (contracts.md section 10), one of the browser-side modules every app serves
// from its own origin, built as one ES module with no other imports at /_static/app_contract.js
// (see SHELL_APP_CONTRACT_PATH in app_manifest.registry). Each served module is its own
// single-entry build (the element context menu's is vite.context_menu.config.ts): an app serves
// only the named files, and entries built together split the modules they share into a chunk
// both would import. Runs AFTER the main build, whose emptyOutDir would otherwise delete this output.
export default defineConfig({
  build: {
    outDir: path.resolve(__dirname, "../imbue/system_interface/static/_static"),
    emptyOutDir: false,
    lib: {
      entry: path.resolve(__dirname, "../../../libs/workspace_ui/src/app_contract.ts"),
      formats: ["es"],
      fileName: () => "app_contract.js",
    },
    minify: false,
  },
});
