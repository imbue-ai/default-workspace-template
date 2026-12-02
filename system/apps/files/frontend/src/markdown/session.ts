/**
 * The page's side of a markdown file's frame: the one party that talks to the Files server for it, and that follows
 * its links.
 *
 * Every message reaching it has been read by `readFrameMessage`; on top of that it resolves each link's and picture's
 * address itself (`references.ts`), so the frame can only ask to go where a link of the page itself could, and only
 * for the bytes of a picture Files serves (`pictures.ts`).
 */

import { pageUrlOf } from "../models/server";
import { MAX_DOCUMENT_PICTURE_BYTES, readPicture, type PictureAnswer } from "./pictures";
import type { FrameMessage, PageMessage, ThemeValues } from "./protocol";
import { referenceOf } from "./references";

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

export type MarkdownViewState = { status: "loading" } | { status: "shown" } | { status: "failed"; message: string };

export interface MarkdownSessionOptions {
  path: string;
  /** The file's text, which the page has read. */
  text: string;
  /** The page's origin, which the file's own address is on. */
  origin: string;
  /** The fragment the page's address ends in, as spelt there, without its `#`: the part of the file to show first. */
  fragment: string;
  send(message: PageMessage, transfer?: Transferable[]): void;
  /** The page's look now. */
  theme(): ThemeValues;
  fetch: Fetch;
  /** The most picture bytes to hand the frame for this document (`MAX_DOCUMENT_PICTURE_BYTES` unless given). */
  pictureBudget?: number;
  /** Follow a link as a link in the page itself would be. */
  followLink(url: string, isNewWindow: boolean): void;
  onChange(): void;
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export class MarkdownSession {
  state: MarkdownViewState = { status: "loading" };
  /** Whether the viewer's code runs, and so hears what the page sends. */
  private isListening = false;
  /** The picture being read, if any: pictures are read one at a time, so the page holds at most one. */
  private reading: Promise<void> = Promise.resolve();
  /** The picture bytes handed to the frame so far. */
  private pictureBytes = 0;

  constructor(private readonly options: MarkdownSessionOptions) {}

  async receive(message: FrameMessage): Promise<void> {
    if (this.state.status === "failed") return;
    switch (message.type) {
      case "ready":
        this.isListening = true;
        this.options.send({ type: "theme", values: this.options.theme() });
        this.options.send({ type: "render", text: this.options.text, fragment: this.options.fragment });
        return;
      case "shown":
        this.update({ status: "shown" });
        return;
      case "failed":
        this.fail("Something in it could not be drawn.");
        return;
      case "link":
        this.follow(message.href, message.isNewWindow);
        return;
      case "picture": {
        const answered = this.reading.then(() => this.answerPicture(message.id, message.source));
        this.reading = answered.catch(() => undefined);
        await answered;
        return;
      }
    }
  }

  /** The page wears another look, which the viewer wears too once it is listening. */
  themeChanged(values: ThemeValues): void {
    if (this.isListening && this.state.status !== "failed") this.options.send({ type: "theme", values });
  }

  /** The viewer's code could not be loaded, in the server's words. */
  codeFailed(error: unknown): void {
    this.fail(messageOf(error));
  }

  /** The frame left the document it was given, so nothing it says or is sent can be trusted to be the viewer's. */
  frameLeft(): void {
    this.fail("The viewer stopped.");
  }

  /** A file or folder opens at its view page (with the fragment the link named), anything else as it is. */
  private follow(href: string, isNewWindow: boolean): void {
    const reference = referenceOf(href, this.options.path, this.options.origin);
    if (reference.kind === "path") {
      const fragment = reference.fragment === "" ? "" : `#${reference.fragment}`;
      this.options.followLink(`${pageUrlOf(reference.path, "view")}${fragment}`, isNewWindow);
    } else if (reference.kind === "elsewhere") {
      this.options.followLink(reference.url, isNewWindow);
    }
  }

  /** Hand the frame a picture's bytes, read only once the frame has the document that shows it, and only while the
   *  document's pictures are within its budget (which the last one handed over may pass, by one picture at most). */
  private async answerPicture(id: number, source: string): Promise<void> {
    if (!this.isListening || this.hasFailed()) return;
    if (this.pictureBytes >= (this.options.pictureBudget ?? MAX_DOCUMENT_PICTURE_BYTES)) {
      this.options.send({ type: "picture-refused", id, refusal: "too-many" });
      return;
    }
    const reference = referenceOf(source, this.options.path, this.options.origin);
    const answer: PictureAnswer =
      reference.kind === "path"
        ? await readPicture(reference.path, this.options.fetch)
        : { refusal: reference.kind === "elsewhere" ? "elsewhere" : "unreadable" };
    // The frame may have left while the picture was read.
    if (this.hasFailed()) return;
    if ("bytes" in answer) {
      const { bytes, mediaType } = answer;
      this.pictureBytes += bytes.byteLength;
      this.options.send({ type: "picture-data", id, bytes, mediaType }, [bytes]);
    } else {
      this.options.send({ type: "picture-refused", id, refusal: answer.refusal });
    }
  }

  private hasFailed(): boolean {
    return this.state.status === "failed";
  }

  private fail(message: string): void {
    this.update({ status: "failed", message });
  }

  private update(state: MarkdownViewState): void {
    this.state = state;
    this.options.onChange();
  }
}
