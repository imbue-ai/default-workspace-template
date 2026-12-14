/**
 * The pictures of the document the frame draws. The frame can read nothing itself, so it asks the page for each
 * picture's bytes by the address the file wrote, once however many places show it, and draws those it is handed from
 * `blob:` URLs of its own; a picture the page does not hand over gives each of its places to its description and the
 * reason it isn't shown.
 */

import type { PictureRefusal } from "../protocol";
import type { RenderedImage } from "./render";

export interface FramePicturesOptions {
  ask(id: number, source: string): void;
  /** A URL a picture draws `blob` from (`URL.createObjectURL`). */
  urlOf(blob: Blob): string;
  revoke(url: string): void;
}

const REFUSAL_WORDS: Readonly<Record<PictureRefusal, string>> = {
  elsewhere: "pictures from the web aren't shown here.",
  missing: "this picture isn't there.",
  "not-a-picture": "this isn't a picture.",
  "too-large": "this picture is too large to show here.",
  "too-many": "this file shows more pictures than can be drawn here.",
  unreadable: "this picture couldn't be read.",
};

/** The last name of a picture's address, to describe a picture the file gave no description. */
function shortNameOf(source: string): string {
  const path = source.split(/[?#]/)[0];
  return (
    path
      .split("/")
      .filter((part) => part !== "")
      .pop() ?? source
  );
}

export class FramePictures {
  /** The places each asked-for picture is shown, by the id it was asked for by. */
  private waiting = new Map<number, RenderedImage[]>();
  private urls: string[] = [];
  private nextId = 0;

  constructor(private readonly options: FramePicturesOptions) {}

  /** Ask for the pictures of a document just drawn, letting go of those of the one drawn before. */
  ask(images: readonly RenderedImage[]): void {
    for (const url of this.urls) this.options.revoke(url);
    this.urls = [];
    this.waiting = new Map();
    const bySource = new Map<string, RenderedImage[]>();
    for (const image of images) {
      const places = bySource.get(image.source);
      if (places === undefined) bySource.set(image.source, [image]);
      else places.push(image);
    }
    for (const [source, places] of bySource) {
      const id = this.nextId++;
      this.waiting.set(id, places);
      this.options.ask(id, source);
    }
  }

  show(id: number, bytes: ArrayBuffer, mediaType: string): void {
    const places = this.take(id);
    if (places.length === 0) return;
    const url = this.options.urlOf(new Blob([bytes], mediaType === "" ? {} : { type: mediaType }));
    this.urls.push(url);
    for (const { element } of places) element.src = url;
  }

  refuse(id: number, refusal: PictureRefusal): void {
    for (const { element, source } of this.take(id)) {
      const note = element.ownerDocument.createElement("span");
      note.className = "markdown-picture-refused";
      note.title = source;
      note.textContent = `${element.alt.trim() || shortNameOf(source)}: ${REFUSAL_WORDS[refusal]}`;
      element.replaceWith(note);
    }
  }

  /** The places of the picture `id` asks for, once: none for one of a document drawn before, or one answered already. */
  private take(id: number): readonly RenderedImage[] {
    const places = this.waiting.get(id) ?? [];
    this.waiting.delete(id);
    return places;
  }
}
