/**
 * The page's side of a viewer frame: the frame a file's view page draws a file in, sandboxed with `allow-scripts`
 * alone and given its document (`frameDocument.ts`) before that loads, and the page's one line to it.
 *
 * The frame's window is heard once, for its bootstrap's word that it is listening, and in that same task the
 * bootstrap is handed one end of a message channel, while the frame can hold nothing but the document the page gave
 * it. The viewer's code then comes on that channel, and the viewer and the page talk on it alone: the frame's window
 * is never heard again, and the channel dies with the frame's document. So a document that takes the viewer's place
 * (a link or a script took the frame elsewhere) can neither ask the page for anything nor be sent anything, however
 * it times its load, and once the frame loads a second document the page closes its end too.
 *
 * What the viewer says is handed on unread: anything the frame runs may have said it, so each viewer reads it as a
 * stranger's.
 */

import { failureOf } from "../models/server";
import { frameDocumentOf } from "./frameDocument";

export interface ViewerFrameOptions {
  /** The file's name, which names the frame to assistive technology. */
  title: string;
  className: string;
  /** The frame's policy, for the nonce its bootstrap is admitted by (`framePolicyOf`). */
  policyOf(nonce: string): string;
  /** The text of the viewer's code, which the frame's bootstrap runs once it comes on the channel. */
  loadCode(): Promise<string>;
  onMessage(data: unknown): void;
  /** The viewer's code could not be loaded. */
  onCodeFailed(error: unknown): void;
  /** The frame loaded a document other than the viewer's. */
  onLeft(): void;
}

function randomNonce(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export class ViewerFrame {
  private frame: HTMLIFrameElement | null = null;
  /** The page's end of the frame's channel, once the bootstrap has been handed the other. */
  private port: MessagePort | null = null;
  /** Whether the bootstrap has been heard: it is heard once, and the frame's window never after. */
  private isBooted = false;

  private readonly hearBootstrap = (event: MessageEvent): void => {
    const frameWindow = this.frame?.contentWindow ?? null;
    if (this.isBooted || frameWindow === null || event.source !== frameWindow) return;
    const data: unknown = event.data;
    if (data === null || typeof data !== "object" || (data as Record<string, unknown>).type !== "booted") return;
    this.isBooted = true;
    const channel = new MessageChannel();
    channel.port1.onmessage = (portEvent: MessageEvent) => this.options.onMessage(portEvent.data);
    this.port = channel.port1;
    frameWindow.postMessage({ type: "port" }, "*", [channel.port2]);
    void this.sendCode();
  };

  constructor(private readonly options: ViewerFrameOptions) {
    window.addEventListener("message", this.hearBootstrap);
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
        this.closePort();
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
    this.port?.postMessage(message, transfer);
  }

  /** The view is gone: hear nothing more. */
  dispose(): void {
    this.frame = null;
    this.closePort();
    window.removeEventListener("message", this.hearBootstrap);
  }

  /** Send the viewer's code on the channel, for the bootstrap to run. */
  private async sendCode(): Promise<void> {
    let code: string;
    try {
      code = await this.options.loadCode();
    } catch (error) {
      this.options.onCodeFailed(error);
      return;
    }
    this.port?.postMessage({ type: "code", code });
  }

  private closePort(): void {
    this.port?.close();
    this.port = null;
  }
}

/** The text of a viewer's code, or of a worker it runs, which the frame runs from a `blob:` URL. */
export async function frameCodeOf(url: string, what: string): Promise<string> {
  const response = await fetch(url);
  if (!response.ok) throw await failureOf(response, what);
  return response.text();
}
