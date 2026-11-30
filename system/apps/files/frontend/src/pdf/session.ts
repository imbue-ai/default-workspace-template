/**
 * The page's side of a PDF's frame: the one party that talks to the Files server for it. It hands the frame the
 * viewer's code, opens the file with its first range, answers each later range and each of PDF.js's own files the
 * frame asks for, follows the document's state for the page's controls, and steers the frame from them.
 *
 * Every message reaching it has been read by `readFrameMessage`; on top of that it reads only ranges inside the one
 * file it opened, and only once it has opened it.
 */

import { assetUrlOf } from "./assets";
import type { FailureReason, FrameMessage, PageMessage } from "./protocol";
import { openRanged, readRange, type PdfOpening } from "./ranges";

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

export type PdfViewState =
  | { status: "loading" }
  | { status: "open"; pageCount: number; page: number; scale: number }
  | { status: "failed"; reason: FailureReason }
  /** The file could not be read from the server, in its words. */
  | { status: "failed"; reason: "read"; message: string };

export interface PdfSessionOptions {
  path: string;
  send(message: PageMessage, transfer: Transferable[]): void;
  /** The text of the viewer's code, or of PDF.js's worker. */
  loadCode(which: "viewer" | "worker"): Promise<string>;
  fetch: Fetch;
  /** Follow a link out of the document as a link in the page itself would be. */
  followLink(url: string, isNewWindow: boolean): void;
  onChange(): void;
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export class PdfSession {
  state: PdfViewState = { status: "loading" };
  private opening: PdfOpening | null = null;

  constructor(private readonly options: PdfSessionOptions) {}

  async receive(message: FrameMessage): Promise<void> {
    switch (message.type) {
      case "booted":
        await this.attempt(async () => this.send({ type: "code", code: await this.options.loadCode("viewer") }));
        return;
      case "ready":
        await this.attempt(async () => {
          const [opening, worker] = await Promise.all([
            openRanged(this.options.path, this.options.fetch),
            this.options.loadCode("worker"),
          ]);
          this.opening = opening;
          const initial = opening.initial.buffer;
          this.send({ type: "open", worker, length: opening.length, initial }, [initial]);
        });
        return;
      case "range": {
        const opening = this.opening;
        if (opening === null || message.end > opening.length || this.state.status === "failed") return;
        await this.attempt(async () => {
          const { path, fetch } = this.options;
          const bytes = (await readRange(path, message.begin, message.end, opening.validator, fetch)).buffer;
          this.send({ type: "range-data", begin: message.begin, bytes }, [bytes]);
        });
        return;
      }
      case "asset": {
        let bytes: ArrayBuffer | null = null;
        try {
          const response = await this.options.fetch(assetUrlOf(message.kind, message.filename));
          if (response.ok) bytes = await response.arrayBuffer();
        } catch {
          // PDF.js goes on without the file, drawing what it can.
        }
        this.send({ type: "asset-data", id: message.id, bytes }, bytes === null ? [] : [bytes]);
        return;
      }
      case "opened":
        this.update({ status: "open", pageCount: message.pageCount, page: 1, scale: 1 });
        return;
      case "view":
        if (this.state.status === "open") this.update({ ...this.state, page: message.page, scale: message.scale });
        return;
      case "failed":
        this.update({ status: "failed", reason: message.reason });
        return;
      case "link":
        this.options.followLink(message.url, message.isNewWindow);
        return;
    }
  }

  /** The frame left the document it was given, so nothing it says or is sent can be trusted to be the viewer's. */
  frameLeft(): void {
    this.update({ status: "failed", reason: "unreadable" });
  }

  goToPage(page: number): void {
    if (this.state.status !== "open") return;
    this.send({ type: "page", page: Math.min(Math.max(1, Math.round(page)), this.state.pageCount) });
  }

  zoom(zoom: "in" | "out" | "page-width"): void {
    if (this.state.status === "open") this.send({ type: "zoom", zoom });
  }

  private send(message: PageMessage, transfer: Transferable[] = []): void {
    this.options.send(message, transfer);
  }

  private update(state: PdfViewState): void {
    this.state = state;
    this.options.onChange();
  }

  /** Do one exchange with the server, and fail the whole view, in the server's words, when it cannot be done. */
  private async attempt(exchange: () => Promise<void>): Promise<void> {
    try {
      await exchange();
    } catch (error) {
      this.update({ status: "failed", reason: "read", message: messageOf(error) });
    }
  }
}
