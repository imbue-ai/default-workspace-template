/**
 * The document of a viewer frame, the frame a file's view page draws a file in (`ViewerFrame.ts`), given to it as its
 * `srcdoc`.
 *
 * The page sandboxes the frame with `allow-scripts` alone, so it has no origin: no cookies, no storage, and no reach
 * into the Files page or the Files API. Its policy lets it reach no network at all, so the page hands it everything by
 * message. The one inline script below says it is listening, takes the one end of a message channel the page hands
 * it at once, and leaves that where the viewer finds it (`pagePort.ts`); the viewer's code comes on that channel, and
 * the script runs it from a `blob:` URL. From then on the viewer and the page talk on that channel alone, and it dies
 * with this document. A viewer adds to the policy only what its own code needs (`FramePolicyAdditions`).
 */

/** What a viewer adds to the policy every viewer frame carries. */
export interface FramePolicyAdditions {
  /** Sources `script-src` takes besides the bootstrap's nonce and `blob:`. */
  readonly scriptSources?: readonly string[];
  /** Further directives, by name, each with its sources. */
  readonly directives?: Readonly<Record<string, string>>;
}

export function framePolicyOf(nonce: string, additions: FramePolicyAdditions = {}): string {
  const scriptSources = [`'nonce-${nonce}'`, "blob:", ...(additions.scriptSources ?? [])];
  return [
    "default-src 'none'",
    `script-src ${scriptSources.join(" ")}`,
    ...Object.entries(additions.directives ?? {}).map(([name, sources]) => `${name} ${sources}`),
    "base-uri 'none'",
    "form-action 'none'",
  ].join("; ");
}

/** Take no drop (a file or link dropped on a frame loads in the viewer's place), say it is listening, take the port
 *  the page hands it (`{ type: "port" }`) as the frame global `pagePort`, and run the viewer's code once it comes on
 *  that port (`{ type: "code" }`). */
const BOOTSTRAP = `
for (const type of ["dragover", "drop"]) addEventListener(type, (event) => event.preventDefault());
addEventListener("message", function boot(event) {
  const data = event.data;
  if (event.source !== parent || event.ports.length !== 1) return;
  if (data === null || typeof data !== "object" || data.type !== "port") return;
  removeEventListener("message", boot);
  const port = event.ports[0];
  self.pagePort = port;
  port.onmessage = (portEvent) => {
    const code = portEvent.data;
    if (code === null || typeof code !== "object" || code.type !== "code") return;
    port.onmessage = null;
    const script = document.createElement("script");
    script.src = URL.createObjectURL(new Blob([code.code], { type: "text/javascript" }));
    document.head.append(script);
  };
});
parent.postMessage({ type: "booted" }, "*");
`;

/** The frame's document, under `policy`, which admits the bootstrap by `nonce`. */
export function frameDocumentOf(nonce: string, policy: string): string {
  return (
    '<!doctype html><html><head><meta charset="utf-8">' +
    `<meta http-equiv="Content-Security-Policy" content="${policy}">` +
    `<script nonce="${nonce}">${BOOTSTRAP}</script>` +
    "</head><body></body></html>"
  );
}
