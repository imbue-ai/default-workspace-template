/**
 * The page's side of a viewer frame: the frame a file's view page draws a file in, sandboxed with `allow-scripts`
 * alone and given its document (`frameDocument.ts`) before that loads, and the page's one line to it.
 *
 * What the frame says is handed on unread: anything the frame runs may have said it, so each viewer reads it as a
 * stranger's. A frame that loads a second document has left the viewer's (a link or a script took it elsewhere), so
 * from then on it is neither heard nor answered.
 */

import { failureOf } from "../models/server";
import { frameDocumentOf } from "./frameDocument";

export interface ViewerFrameOptions {
  /** The file's name, which names the frame to assistive technology. */
  title: string;
  className: string;
  /** The frame's policy, for the nonce its bootstrap is admitted by (`framePolicyOf`). */
  policyOf(nonce: string): string;
  onMessage(data: unknown): void;
  /** The frame loaded a document other than the viewer's. */
  onLeft(): void;
}

function randomNonce(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export class ViewerFrame {
  private frame: HTMLIFrameElement | null = null;

  private readonly hear = (event: MessageEvent): void => {
    if (this.frame === null || event.source !== this.frame.contentWindow) return;
    this.options.onMessage(event.data);
  };

  constructor(private readonly options: ViewerFrameOptions) {
    window.addEventListener("message", this.hear);
  }

  /** Make the frame in `host`, an element the page's view never fills itself. */
  mount(host: Element): void {
    const iframe = document.createElement("iframe");
    iframe.className = this.options.className;
    iframe.title = this.options.title;
    iframe.setAttribute("sandbox", "allow-scripts");
    const nonce = randomNonce();
    iframe.srcdoc = frameDocumentOf(nonce, this.options.policyOf(nonce));
    let loads = 0;
    iframe.addEventListener("load", () => {
      loads += 1;
      if (loads > 1) {
        this.frame = null;
        this.options.onLeft();
      }
    });
    this.frame = iframe;
    host.append(iframe);
  }

  /** The view took the frame's host away. */
  unmount(): void {
    this.frame = null;
  }

  post(message: unknown, transfer: Transferable[] = []): void {
    this.frame?.contentWindow?.postMessage(message, "*", transfer);
  }

  /** The view is gone: hear nothing more. */
  dispose(): void {
    this.frame = null;
    window.removeEventListener("message", this.hear);
  }
}

/** The text of a viewer's code, or of a worker it runs, which the frame runs from a `blob:` URL. */
export async function frameCodeOf(url: string, what: string): Promise<string> {
  const response = await fetch(url);
  if (!response.ok) throw await failureOf(response, what);
  return response.text();
}
