/**
 * The policy of the frame a markdown file is drawn in: every viewer frame's (`viewerFrame/frameDocument.ts`), plus
 * styles, which may be inline since the viewer sets its own (a file's own are taken out before it is drawn), and
 * pictures the frame itself holds: those written into the file (`data:`) and those the page reads and hands it
 * (`blob:`).
 */

import { framePolicyOf } from "../viewerFrame/frameDocument";

export function markdownFramePolicyOf(nonce: string): string {
  return framePolicyOf(nonce, { directives: { "style-src": "'unsafe-inline'", "img-src": "blob: data:" } });
}
