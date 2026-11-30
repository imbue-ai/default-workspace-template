/**
 * The messages between a PDF's view page and the frame its PDF is drawn in (`frame/main.ts`).
 *
 * The frame runs PDF.js on bytes nobody vouches for, so it has no origin and no network, and everything it says is
 * read as if a stranger said it: `readFrameMessage` takes only the shapes below, a range of the one file being shown,
 * one of PDF.js's own files by a plain name, or a link to the web, mail, or a phone. The page trusts nothing else in
 * a message, and the frame can ask for nothing else.
 */

/** How many bytes PDF.js reads at a time, and so how many the page's first read of a file asks for: PDF.js takes
 *  the bytes it starts with only as whole reads of this size, or as the whole file. */
export const RANGE_CHUNK_BYTES = 64 * 1024;

/** The kinds of file of its own PDF.js asks for while it reads a document: a character map, a standard font, or
 *  an image decoder's WebAssembly. */
export type AssetKind = "cMapUrl" | "standardFontDataUrl" | "wasmUrl";

/** Why a PDF could not be shown. */
export type FailureReason = "unreadable" | "password";

/** Frame to page. */
export type FrameMessage =
  /** The frame's bootstrap listens for the viewer's code. */
  | { type: "booted" }
  /** The viewer's code runs and waits for the document. */
  | { type: "ready" }
  /** PDF.js wants bytes `begin` up to (not including) `end`. */
  | { type: "range"; begin: number; end: number }
  /** PDF.js wants one of its own files; answered with the same `id`. */
  | { type: "asset"; id: number; kind: AssetKind; filename: string }
  | { type: "opened"; pageCount: number }
  /** The page most in view, and the zoom as a multiple of the PDF's own size. */
  | { type: "view"; page: number; scale: number }
  | { type: "failed"; reason: FailureReason }
  /** A link in the document to somewhere outside it was followed. */
  | { type: "link"; url: string; isNewWindow: boolean };

/** Page to frame. */
export type PageMessage =
  /** The viewer's code, which the bootstrap runs. */
  | { type: "code"; code: string }
  /** The document to show: PDF.js's worker code, the file's length, and its first bytes (all of them for a file no
   *  longer than they are). */
  | { type: "open"; worker: string; length: number; initial: ArrayBuffer }
  | { type: "range-data"; begin: number; bytes: ArrayBuffer }
  /** An asset's bytes, or null for one that could not be read. */
  | { type: "asset-data"; id: number; bytes: ArrayBuffer | null }
  | { type: "zoom"; zoom: "in" | "out" | "page-width" }
  | { type: "page"; page: number };

/** The plain names PDF.js asks its own files by, by kind: a character map or standard font from its package, or one
 *  of the two image decoders shipped with the build. */
const ASSET_NAMES: Record<AssetKind, RegExp> = {
  cMapUrl: /^[A-Za-z0-9][A-Za-z0-9_-]*\.bcmap$/,
  standardFontDataUrl: /^[A-Za-z0-9][A-Za-z0-9_-]*\.(?:pfb|ttf)$/,
  wasmUrl: /^(?:jbig2|openjpeg)\.wasm$/,
};

/** The schemes a link out of a PDF may have: PDF.js itself makes links only to these (and ftp:, which goes nowhere
 *  here). */
const LINK_PROTOCOLS: ReadonlySet<string> = new Set(["http:", "https:", "mailto:", "tel:"]);

function isWholeNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

const ASSET_KINDS: readonly unknown[] = Object.keys(ASSET_NAMES);

function isAssetKind(value: unknown): value is AssetKind {
  return ASSET_KINDS.includes(value);
}

function isLinkOut(url: unknown): url is string {
  if (typeof url !== "string") return false;
  try {
    return LINK_PROTOCOLS.has(new URL(url).protocol);
  } catch {
    return false;
  }
}

/** A message from the frame, if it is one of the frame's; null for anything else. */
export function readFrameMessage(data: unknown): FrameMessage | null {
  if (data === null || typeof data !== "object") return null;
  const message = data as Record<string, unknown>;
  switch (message.type) {
    case "booted":
    case "ready":
      return { type: message.type };
    case "range": {
      const { begin, end } = message;
      return isWholeNumber(begin) && isWholeNumber(end) && end > begin ? { type: "range", begin, end } : null;
    }
    case "asset": {
      const { id, kind, filename } = message;
      if (!isWholeNumber(id) || !isAssetKind(kind) || typeof filename !== "string") return null;
      return ASSET_NAMES[kind].test(filename) ? { type: "asset", id, kind, filename } : null;
    }
    case "opened": {
      const { pageCount } = message;
      return isWholeNumber(pageCount) && pageCount > 0 ? { type: "opened", pageCount } : null;
    }
    case "view": {
      const { page, scale } = message;
      return isWholeNumber(page) && typeof scale === "number" && Number.isFinite(scale) && scale > 0
        ? { type: "view", page, scale }
        : null;
    }
    case "failed": {
      const { reason } = message;
      return reason === "unreadable" || reason === "password" ? { type: "failed", reason } : null;
    }
    case "link": {
      const { url, isNewWindow } = message;
      return isLinkOut(url) && typeof isNewWindow === "boolean" ? { type: "link", url, isNewWindow } : null;
    }
    default:
      return null;
  }
}

/** Why PDF.js could not open a document: it is protected by a password, or it cannot be read at all. */
export function failureReasonOf(error: unknown): FailureReason {
  const name = error !== null && typeof error === "object" ? (error as { name?: unknown }).name : undefined;
  return name === "PasswordException" ? "password" : "unreadable";
}
