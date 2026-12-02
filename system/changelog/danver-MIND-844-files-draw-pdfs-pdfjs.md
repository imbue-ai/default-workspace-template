- Files' frontend depends on `pdfjs-dist` 6.5.438 (Apache-2.0), pinned exactly. PDF.js's optional native canvas, `@napi-rs/canvas`, which only Node uses, is overridden in `system/package.json` with an empty package (`@favware/skip-dependency`), so workspaces don't install its 30 MB binary.

- The shared icon set (`system/libs/workspace_ui/src/components/icons.ts`) gains Lucide's `minus`, beside `plus`.
