import { defineConfig } from "vite";
import path from "path";

// The element context menu (the element-reference-menu plan), served beside the app contract at
// /_static/context_menu.js (see SHELL_CONTEXT_MENU_PATH in app_manifest.registry): one ES module
// bundling the reference and row modules and the icon strings, with no imports of its own. Its own
// build for the reason vite.contract.config.ts gives. Runs AFTER the main build, whose emptyOutDir
// would otherwise delete this output.
export default defineConfig({
  build: {
    outDir: path.resolve(__dirname, "../imbue/system_interface/static/_static"),
    emptyOutDir: false,
    lib: {
      entry: path.resolve(__dirname, "../../../libs/workspace_ui/src/context_menu.ts"),
      formats: ["es"],
      fileName: () => "context_menu.js",
    },
    minify: false,
  },
});
