import { defineConfig } from "vite";
import path from "path";

// The imbue character for a page built as plain HTML: /_static/workspace_character.js, a classic script that
// defines <imbue-character>. Apart from the page kit, which every plain page loads before its first paint, so only a
// page that draws the character carries its rig. Runs AFTER the main build, whose emptyOutDir would otherwise delete
// this output.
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
