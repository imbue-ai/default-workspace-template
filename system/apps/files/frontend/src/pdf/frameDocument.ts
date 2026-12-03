/**
 * The document of the frame a PDF is drawn in, given to it as its `srcdoc`.
 *
 * The page sandboxes the frame with `allow-scripts` alone, so it has no origin: no cookies, no storage, and no reach
 * into the Files page or the Files API. Its policy lets it reach no network at all, so the page hands it everything
 * by message: the viewer's code, which the one inline script below runs from a `blob:` URL, PDF.js's worker code, and
 * the PDF's bytes. WebAssembly may compile, for the image decoders PDF.js runs in its worker; styles may be inline,
 * since PDF.js positions every piece of a page with them.
 */

export function framePolicyOf(nonce: string): string {
  return [
    "default-src 'none'",
    `script-src 'nonce-${nonce}' blob: 'wasm-unsafe-eval'`,
    "worker-src blob:",
    "style-src 'unsafe-inline'",
    "img-src blob: data:",
    "font-src blob: data:",
    "base-uri 'none'",
    "form-action 'none'",
  ].join("; ");
}

/** Run the viewer's code once the page sends it (`{ type: "code" }`), and say it is listening. */
const BOOTSTRAP = `
addEventListener("message", function boot(event) {
  const data = event.data;
  if (event.source !== parent || data === null || typeof data !== "object" || data.type !== "code") return;
  removeEventListener("message", boot);
  const script = document.createElement("script");
  script.src = URL.createObjectURL(new Blob([data.code], { type: "text/javascript" }));
  document.head.append(script);
});
parent.postMessage({ type: "booted" }, "*");
`;

export function frameDocumentOf(nonce: string): string {
  return (
    '<!doctype html><html><head><meta charset="utf-8">' +
    `<meta http-equiv="Content-Security-Policy" content="${framePolicyOf(nonce)}">` +
    `<script nonce="${nonce}">${BOOTSTRAP}</script>` +
    "</head><body></body></html>"
  );
}
