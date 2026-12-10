import { defineConfig } from "vite";
import path from "path";

// /_static/workspace_character.js, the <imbue-character> script (see workspace_ui's page/workspace_character.ts).
// Runs AFTER the main build, whose emptyOutDir would otherwise delete this output.
export default defineConfig({
  build: {
    outDir: path.resolve(__dirname, "../imbue/system_interface/static/_static"),
    emptyOutDir: false,
    lib: {
      entry: path.resolve(__dirname, "../../../libs/workspace_ui/src/page/workspace_character.ts"),
      name: "workspaceCharacter",
      formats: ["iife"],
      fileName: () => "workspace_character.js",
    },
    minify: false,
    rolldownOptions: { output: { strict: true } },
  },
});
