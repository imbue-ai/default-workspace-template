/**
 * Reading a PDF in ranges, so a large one shows its first page without the whole file being fetched: the Files server
 * honours `Range` for a workspace file and passes it on to a computer's, and PDF.js asks for the ranges it needs.
 *
 * The file's length comes from the first answer's `Content-Range`, which every server here sends, rather than from a
 * HEAD, which a computer's file server answers without a length. Each later read names the version the first answer
 * was (`If-Range`), so a file rewritten while it is open fails to read rather than mixing two versions' bytes.
 */

import { ServerError, failureOf, urlOf } from "../models/server";

/** How many bytes each read asks for: the first one, and each range PDF.js asks for after it. */
export const RANGE_CHUNK_BYTES = 64 * 1024;

export interface PdfOpening {
  length: number;
  /** The file's first bytes: all of them when the file is no longer than one read. */
  initial: Uint8Array;
  /** The version the first answer was, to name in each later read: its ETag, else its Last-Modified. */
  validator: string | null;
}

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

const CONTENT_RANGE = /^bytes (?:(\d+)-\d+|\*)\/(\d+)$/;

function browserFetch(url: string, init?: RequestInit): Promise<Response> {
  return fetch(url, init);
}

/** The file's whole length that a `Content-Range` header gives, or null when it gives none. */
export function contentRangeLength(header: string | null): number | null {
  const match = header === null ? null : CONTENT_RANGE.exec(header.trim());
  return match === null ? null : Number(match[2]);
}

/** Where the bytes of a 206 start, or null when the header names no range. */
function rangeStartOf(header: string | null): number | null {
  const match = header === null ? null : CONTENT_RANGE.exec(header.trim());
  return match === null || match[1] === undefined ? null : Number(match[1]);
}

/** The version to name in `If-Range`, which takes only a strong ETag or a date. */
function validatorOf(response: Response): string | null {
  const etag = response.headers.get("ETag");
  if (etag !== null && !etag.startsWith("W/")) return etag;
  return response.headers.get("Last-Modified");
}

/** Read the start of the file at `path`, and learn its length. */
export async function openRanged(path: string, fetchFn: Fetch = browserFetch): Promise<PdfOpening> {
  const what = `Couldn't read ${path}`;
  const response = await fetchFn(urlOf(path), { headers: { Range: `bytes=0-${RANGE_CHUNK_BYTES - 1}` } });
  const validator = validatorOf(response);
  if (response.status === 200) {
    const initial = new Uint8Array(await response.arrayBuffer());
    return { length: initial.length, initial, validator };
  }
  const contentRange = response.headers.get("Content-Range");
  if (response.status === 416 && contentRangeLength(contentRange) === 0) {
    return { length: 0, initial: new Uint8Array(), validator };
  }
  if (response.status !== 206) throw await failureOf(response, what);
  const length = contentRangeLength(contentRange);
  if (length === null || rangeStartOf(contentRange) !== 0) {
    throw new ServerError(`${what}: the server sent the wrong part of it`, response.status);
  }
  return { length, initial: new Uint8Array(await response.arrayBuffer()), validator };
}

/** Read bytes `begin` up to (not including) `end` of the version of the file `openRanged` read. */
export async function readRange(
  path: string,
  begin: number,
  end: number,
  validator: string | null,
  fetchFn: Fetch = browserFetch,
): Promise<Uint8Array> {
  const what = `Couldn't read ${path}`;
  const headers: Record<string, string> = { Range: `bytes=${begin}-${end - 1}` };
  if (validator !== null) headers["If-Range"] = validator;
  const response = await fetchFn(urlOf(path), { headers });
  if (response.status === 200) {
    throw new ServerError(`${what}: it changed while it was open. Open it again to see it now.`, response.status);
  }
  if (response.status !== 206) throw await failureOf(response, what);
  if (rangeStartOf(response.headers.get("Content-Range")) !== begin) {
    throw new ServerError(`${what}: the server sent the wrong part of it`, response.status);
  }
  return new Uint8Array(await response.arrayBuffer());
}
