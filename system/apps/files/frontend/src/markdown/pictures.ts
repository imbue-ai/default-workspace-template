/**
 * Reading a picture a markdown file shows, for its frame, which can read nothing itself: only a file the Files server
 * serves (the workspace's, or a computer's share), only by a name that is a picture's, no more of it than a picture
 * would hold, and only until its deadline.
 */

import { hasImageThumbnail } from "../models/fileKinds";
import { nameOf } from "../models/paths";
import { urlOf } from "../models/server";
import type { PictureRefusal } from "./protocol";

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

/** The most of one picture the page reads: far past a chart or a photo, well short of a file that would only fill
 *  the frame's memory. */
export const MAX_PICTURE_BYTES = 20 * 1024 * 1024;

/** The most picture bytes the page hands one document's frame: dozens of photos, short of what a file naming many
 *  large pictures, or one under many addresses, would make the frame hold. */
export const MAX_DOCUMENT_PICTURE_BYTES = 256 * 1024 * 1024;

export type PictureAnswer =
  { readonly bytes: ArrayBuffer; readonly mediaType: string } | { readonly refusal: PictureRefusal };

/** Read the picture at `path`, giving up on it once `signal` aborts (its deadline). */
export async function readPicture(path: string, fetchFn: Fetch, signal: AbortSignal): Promise<PictureAnswer> {
  // Written into an address, any other path would leave the Files origin (`//host/...`) or depend on the page's own.
  if (!path.startsWith("/") || path.startsWith("//")) return { refusal: "unreadable" };
  if (!hasImageThumbnail(nameOf(path))) return { refusal: "not-a-picture" };
  try {
    const response = await fetchFn(urlOf(path), { signal });
    if (response.status === 404) return { refusal: "missing" };
    if (!response.ok) return { refusal: "unreadable" };
    if (Number(response.headers.get("Content-Length") ?? "0") > MAX_PICTURE_BYTES) {
      void response.body?.cancel();
      return { refusal: "too-large" };
    }
    const bytes = await bytesUpTo(response, MAX_PICTURE_BYTES, signal);
    if (bytes === null) return { refusal: "too-large" };
    const mediaType = (response.headers.get("Content-Type") ?? "").split(";")[0].trim();
    return { bytes, mediaType: mediaType.startsWith("image/") ? mediaType : "" };
  } catch {
    return { refusal: "unreadable" };
  }
}

/** A response's body, or null once it runs past `limit` bytes, which stops the read there. Once `signal` aborts the
 *  read stops and throws, whatever the body's own stream does with the signal. */
async function bytesUpTo(response: Response, limit: number, signal: AbortSignal): Promise<ArrayBuffer | null> {
  const reader = response.body?.getReader();
  if (reader === undefined) return new ArrayBuffer(0);
  const stop = (): void => void reader.cancel(signal.reason);
  signal.addEventListener("abort", stop, { once: true });
  try {
    const chunks: Uint8Array[] = [];
    let length = 0;
    for (;;) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (done) break;
      length += value.byteLength;
      if (length > limit) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(length);
    let at = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, at);
      at += chunk.byteLength;
    }
    return bytes.buffer;
  } finally {
    signal.removeEventListener("abort", stop);
  }
}
