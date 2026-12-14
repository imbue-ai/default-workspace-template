/**
 * The Files server (system/apps/files/src/files_app/server.py). It serves the filesystem root, and a computer's shared
 * files under `/__remote/<device>/`, and speaks plain HTTP and WebDAV verbs on a path's own URL: `?json` describes a
 * folder or file, `?zip` archives a folder, PUT writes a file, MKCOL makes a folder, MOVE renames, DELETE removes.
 * Every folder and file page it serves is this app's index.html with the path's description, base64 JSON, filled
 * into `#index-data`.
 */

import { nonEmptyString, readFailure, type RequestKind } from "@imbue/workspace-ui/src/models/failure";
import { HttpError, fetchOrNotAnswered, readResponseFailure } from "@imbue/workspace-ui/src/models/http";

import { childPath, encodePath } from "./paths";

/** One entry of a folder as the server lists it. A folder's `size` is how many entries it holds; `mtime` is in
 *  milliseconds. */
export interface EntryRecord {
  name: string;
  is_folder: boolean;
  is_symlink: boolean;
  size: number;
  mtime: number;
}

/** What the server says of a path: a folder and its entries, or a file, whether it is small and reads as text, and
 *  its size in bytes (null for what is not a file that can be read). */
export type PageData =
  | { kind: "folder"; entries: EntryRecord[]; stamp?: string | null }
  | { kind: "file"; is_text: boolean; size: number | null };

/** An entry of a folder as the app holds it. */
export interface Entry {
  /** The name in its folder. */
  name: string;
  path: string;
  isFolder: boolean;
  isSymlink: boolean;
  /** Bytes for a file, entries for a folder. */
  size: number;
  mtime: number;
}

export function entryOf(folder: string, record: EntryRecord): Entry {
  return {
    name: record.name,
    path: childPath(folder, record.name, record.is_folder),
    isFolder: record.is_folder,
    isSymlink: record.is_symlink,
    size: record.size,
    mtime: record.mtime,
  };
}

/** The page data the server filled into this document, or null outside the server (a test, the dev server). */
export function readPageData(document: Document): PageData | null {
  const template = document.getElementById("index-data");
  const encoded = template?.innerHTML.trim() ?? "";
  if (encoded === "" || encoded.startsWith("__")) return null;
  const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes)) as PageData;
}

/** The URL of a path's own content: a file's bytes, a folder's page. */
export function urlOf(path: string): string {
  return encodePath(path);
}

/** A file's page in the app: `view` shows it, `edit` opens it in the editor. */
export function pageUrlOf(path: string, page: "view" | "edit"): string {
  return `${urlOf(path)}?${page}`;
}

/** Where a download of a path comes from: the file's bytes as an attachment, or a folder as a zip. */
export function downloadUrlOf(path: string, isFolder: boolean): string {
  return `${urlOf(path)}?${isFolder ? "zip" : "download"}`;
}

/** A refusal as the PDF viewer reads it (``pdf/``): what was being done, then what the server said. */
export class ServerError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/** What a refusal's body says: an ``ErrorResponse``'s sentence for people, else its ``detail``; the body itself when it
 *  is not one. */
function refusalTextOf(body: string): string {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return body;
  }
  if (typeof parsed !== "object" || parsed === null) return body;
  const refusal = parsed as Record<string, unknown>;
  return nonEmptyString(refusal.user_facing_message) ?? nonEmptyString(refusal.detail) ?? "";
}

/** What the server said in refusing, as an error that starts with `what`. */
export async function failureOf(response: Response, what: string): Promise<ServerError> {
  let detail: string;
  try {
    detail = refusalTextOf((await response.text()).trim());
  } catch {
    detail = "";
  }
  const reason = detail === "" || detail.startsWith("<") ? response.statusText || `error ${response.status}` : detail;
  return new ServerError(`${what}: ${reason}`, response.status);
}

/** ``fetch`` that throws an ``HttpError`` for a refusal or a request nothing answered. */
async function send(url: string, init: RequestInit, requestKind: RequestKind): Promise<Response> {
  const response = await fetchOrNotAnswered(url, init, requestKind);
  if (!response.ok) throw await readResponseFailure(response, requestKind);
  return response;
}

export interface Listing {
  /** False for a folder that is not there. */
  exists: boolean;
  entries: Entry[];
  /** The folder's stamp as it was just before it was read (see `folderStamps`); null where there is none. */
  stamp?: string | null;
}

export async function listFolder(folder: string, signal?: AbortSignal): Promise<Listing> {
  const response = await fetchOrNotAnswered(`${urlOf(folder)}?json`, { signal }, "read");
  if (response.status === 404) return { exists: false, entries: [] };
  if (!response.ok) throw await readResponseFailure(response, "read");
  const data = (await response.json()) as PageData;
  if (data.kind !== "folder") {
    const body = {
      detail: `${folder} is a file, not a folder.`,
      user_facing_message: "It's a file, not a folder.",
      routine: true,
    };
    throw new HttpError(readFailure({ status: 400, body, rawText: null, requestKind: "read" }));
  }
  return { exists: true, entries: data.entries.map((record) => entryOf(folder, record)), stamp: data.stamp ?? null };
}

/** Where each workspace folder stands, by the path asked: a stamp that moves when anything in it is added, removed or
 *  renamed, or null for a path that is not a folder. One stat a folder on the server. */
export async function folderStamps(folders: readonly string[]): Promise<Record<string, string | null>> {
  const query = folders.map((folder) => `path=${encodeURIComponent(folder)}`).join("&");
  const response = await send(`/__files/api/stamps?${query}`, {}, "read");
  return ((await response.json()) as { stamps: Record<string, string | null> }).stamps;
}

/** Whether anything, file or folder, is at `path`. Asked without the trailing slash, so it is the same question for
 *  a file and a folder, in the workspace or on a computer. */
export async function exists(path: string): Promise<boolean> {
  const response = await fetchOrNotAnswered(urlOf(path.replace(/\/+$/, "")), { method: "HEAD" }, "read");
  return response.ok;
}

/** Why a download of `path` did not start, asked of the server again: its refusal in full, where the frame a download
 *  loads in reads only its words. Null when the server answers with the download this time, which is not read. */
export async function downloadRefusal(path: string, isFolder: boolean): Promise<HttpError | null> {
  const request = new AbortController();
  try {
    const headers = { Accept: "application/json" };
    await send(downloadUrlOf(path, isFolder), { signal: request.signal, headers }, "read");
    return null;
  } catch (error) {
    if (error instanceof HttpError) return error;
    throw error;
  } finally {
    request.abort();
  }
}

export async function deletePath(path: string): Promise<void> {
  await send(urlOf(path), { method: "DELETE" }, "change");
}

export async function movePath(from: string, to: string): Promise<void> {
  const destination = new URL(urlOf(to), window.location.href).href;
  await send(urlOf(from), { method: "MOVE", headers: { Destination: destination } }, "change");
}

export async function createFolder(path: string): Promise<void> {
  await send(urlOf(path), { method: "MKCOL" }, "change");
}

export async function writeFile(path: string, body: BodyInit): Promise<void> {
  await send(urlOf(path), { method: "PUT", body }, "change");
}

export async function readText(path: string, signal?: AbortSignal, maxBytes?: number): Promise<string> {
  const headers: Record<string, string> = maxBytes === undefined ? {} : { Range: `bytes=0-${maxBytes - 1}` };
  const response = await send(urlOf(path), { signal, headers }, "read");
  return response.text();
}

export interface Upload {
  done: Promise<void>;
  abort(): void;
}

function parsedJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    // Not JSON (an error page, a proxy's plain text): quoted behind "See details".
    return null;
  }
}

/** PUT a file with progress, which fetch cannot report. The server creates the folders above it as needed. A refusal
 *  or a dropped connection rejects with an ``HttpError``; a canceled upload with an ``AbortError``. */
export function uploadFile(path: string, file: Blob, onProgress: (loaded: number) => void): Upload {
  const request = new XMLHttpRequest();
  const done = new Promise<void>((resolve, reject) => {
    request.upload.addEventListener("progress", (event) => onProgress(event.loaded));
    request.addEventListener("load", () => {
      if (request.status >= 200 && request.status < 300) {
        resolve();
        return;
      }
      const rawText = request.responseText;
      reject(
        new HttpError(
          readFailure({ status: request.status, body: parsedJson(rawText), rawText, requestKind: "change" }),
        ),
      );
    });
    request.addEventListener("error", () =>
      reject(
        new HttpError(
          readFailure({ status: 0, body: null, rawText: "The connection was lost", requestKind: "change" }),
        ),
      ),
    );
    request.addEventListener("abort", () => reject(new DOMException("Canceled", "AbortError")));
  });
  request.open("PUT", urlOf(path));
  request.send(file);
  return { done, abort: () => request.abort() };
}
