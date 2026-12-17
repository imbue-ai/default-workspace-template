/**
 * The policy of the frame a PDF is drawn in: every viewer frame's (`viewerFrame/frameDocument.ts`), plus what PDF.js
 * needs. WebAssembly may compile, for the image decoders PDF.js runs in its worker, which starts from a `blob:` URL;
 * styles may be inline, since PDF.js positions every piece of a page with them; pictures and fonts come only from
 * what the frame itself holds.
 */

import { framePolicyOf } from "../viewerFrame/frameDocument";

export function pdfFramePolicyOf(nonce: string): string {
  return framePolicyOf(nonce, {
    scriptSources: ["'wasm-unsafe-eval'"],
    directives: {
      "worker-src": "blob:",
      "style-src": "'unsafe-inline'",
      "img-src": "blob: data:",
      "font-src": "blob: data:",
    },
  });
}
