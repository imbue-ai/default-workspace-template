/**
 * The vite plugin that ships the PDF frame's runtime files with the Files build, at the stable paths `assets.ts`
 * names: every character map and standard font `pdfjs-dist` carries, its two image decoders' WebAssembly (not its
 * scripting engine's, since nothing here runs a PDF's JavaScript, nor its colour engine's, which PDF.js does not use
 * when its worker cannot fetch), each folder's licences, and PDF.js's own licence, which a minified bundle drops.
 */

import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import type { Plugin } from "vite";

import { ASSET_FOLDERS, PDFJS_ASSETS_PATH } from "./assets";

interface RuntimeAsset {
  /** The path under `PDFJS_ASSETS_PATH`. */
  served: string;
  source: string;
}

const WASM_FILES = [
  "jbig2.wasm",
  "openjpeg.wasm",
  "LICENSE_JBIG2",
  "LICENSE_OPENJPEG",
  "LICENSE_PDFJS_JBIG2",
  "LICENSE_PDFJS_OPENJPEG",
];

function runtimeAssets(): RuntimeAsset[] {
  const require = createRequire(import.meta.url);
  // The package exports no package.json, so its root is found from its entry file (`build/pdf.mjs`).
  const packageRoot = path.dirname(path.dirname(require.resolve("pdfjs-dist")));
  const folderAssets = (folder: string, names: readonly string[]): RuntimeAsset[] =>
    names.map((name) => ({ served: `${folder}${name}`, source: path.join(packageRoot, folder, name) }));
  const listed = (folder: string): string[] => fs.readdirSync(path.join(packageRoot, folder)).sort();
  const assets: RuntimeAsset[] = [
    { served: "LICENSE", source: path.join(packageRoot, "LICENSE") },
    ...folderAssets(ASSET_FOLDERS.cMapUrl, listed(ASSET_FOLDERS.cMapUrl)),
    ...folderAssets(ASSET_FOLDERS.standardFontDataUrl, listed(ASSET_FOLDERS.standardFontDataUrl)),
    ...folderAssets(ASSET_FOLDERS.wasmUrl, WASM_FILES),
  ];
  for (const asset of assets) {
    if (!fs.existsSync(asset.source)) {
      throw new Error(`PDF.js's file ${asset.served} is not at ${asset.source}; has the package's layout changed?`);
    }
  }
  return assets;
}

export function pdfRuntimeAssets(): Plugin {
  return {
    name: "files:pdf-runtime-assets",
    apply: "build",
    generateBundle() {
      for (const asset of runtimeAssets()) {
        this.emitFile({
          type: "asset",
          fileName: `${PDFJS_ASSETS_PATH}${asset.served}`,
          source: fs.readFileSync(asset.source),
        });
      }
    },
  };
}
