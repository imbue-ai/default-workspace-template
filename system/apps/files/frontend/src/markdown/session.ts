/**
 * The page's side of a markdown file's frame: the one party that talks to the Files server for it, and that follows
 * its links.
 *
 * Every message reaching it has been read by `readFrameMessage`; on top of that it resolves each link's and picture's
 * address itself (`references.ts`), so the frame can only ask to go where a link of the page itself could, and only
 * for the bytes of a picture Files serves (`pictures.ts`).
 */

import { pageUrlOf } from "../models/server";
import { MAX_DOCUMENT_PICTURE_BYTES, MAX_PICTURE_BYTES, readPicture, type PictureAnswer } from "./pictures";
import type { FrameMessage, PageMessage, ThemeValues } from "./protocol";
import { referenceOf } from "./references";

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

/** How many pictures are read at once: one that never comes holds back no other, and the page holds a few at most. */
const PICTURES_READ_AT_ONCE = 4;

/** How long the page waits for one picture before giving up on it: time for a large one from a computer on a slow
 *  link. */
const PICTURE_DEADLINE_MS = 60_000;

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
  /** The most picture bytes to read for this document (`MAX_DOCUMENT_PICTURE_BYTES` unless given). */
  pictureBudget?: number;
  /** How long to wait for one picture (`PICTURE_DEADLINE_MS` unless given). */
  pictureDeadlineMs?: number;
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
  /** How many pictures are being read, and the pictures waiting to be. */
  private reading = 0;
  private readonly waitingToRead: (() => void)[] = [];
  /** The picture bytes read for this document so far; a picture refused as too large counts as the most it took. */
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
      case "picture":
        await this.turnToRead();
        try {
          await this.answerPicture(message.id, message.source);
        } finally {
          this.doneReading();
        }
        return;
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

  /** Wait until fewer than `PICTURES_READ_AT_ONCE` pictures are being read, in the order the pictures were asked for. */
  private async turnToRead(): Promise<void> {
    if (this.reading < PICTURES_READ_AT_ONCE) {
      this.reading += 1;
      return;
    }
    await new Promise<void>((resolve) => this.waitingToRead.push(resolve));
  }

  /** Hand a finished read's turn to the next picture waiting, if any. */
  private doneReading(): void {
    const next = this.waitingToRead.shift();
    if (next === undefined) this.reading -= 1;
    else next();
  }

  /** Hand the frame a picture's bytes, read only once the frame has the document that shows it, and only while the
   *  document's pictures are within its budget (which the reads under way may pass, by a few pictures at most). */
  private async answerPicture(id: number, source: string): Promise<void> {
    if (!this.isListening || this.hasFailed()) return;
    if (this.pictureBytes >= (this.options.pictureBudget ?? MAX_DOCUMENT_PICTURE_BYTES)) {
      this.options.send({ type: "picture-refused", id, refusal: "too-many" });
      return;
    }
    const reference = referenceOf(source, this.options.path, this.options.origin);
    const answer: PictureAnswer =
      reference.kind === "path"
        ? await readPicture(
            reference.path,
            this.options.fetch,
            AbortSignal.timeout(this.options.pictureDeadlineMs ?? PICTURE_DEADLINE_MS),
          )
        : { refusal: reference.kind === "elsewhere" ? "elsewhere" : "unreadable" };
    // The frame may have left while the picture was read.
    if (this.hasFailed()) return;
    if ("bytes" in answer) {
      const { bytes, mediaType } = answer;
      this.pictureBytes += bytes.byteLength;
      this.options.send({ type: "picture-data", id, bytes, mediaType }, [bytes]);
    } else {
      if (answer.refusal === "too-large") this.pictureBytes += MAX_PICTURE_BYTES;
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
