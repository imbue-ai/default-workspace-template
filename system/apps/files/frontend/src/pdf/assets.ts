/**
 * Where PDF.js's own files sit in the Files build: its character maps, standard fonts, and image decoders, under
 * stable names in a subfolder, which the Files server has a browser revalidate (`built_assets.py`). The PDF frame
 * cannot fetch, so the page reads each one it asks for from here (`PdfViewer.ts`); `runtimeAssets.ts` puts them here.
 */

import type { AssetKind } from "./protocol";

/** The subfolder of the build that holds them, beside PDF.js's licence. */
export const PDFJS_ASSETS_PATH = "pdfjs/";

/** The folder of `PDFJS_ASSETS_PATH` holding each kind, which is the folder of the `pdfjs-dist` package it comes from. */
export const ASSET_FOLDERS: Record<AssetKind, string> = {
  cMapUrl: "cmaps/",
  standardFontDataUrl: "standard_fonts/",
  wasmUrl: "wasm/",
};

export function assetUrlOf(kind: AssetKind, filename: string): string {
  return `${import.meta.env.BASE_URL}${PDFJS_ASSETS_PATH}${ASSET_FOLDERS[kind]}${filename}`;
}
