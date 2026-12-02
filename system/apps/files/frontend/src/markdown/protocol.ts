/**
 * The messages between a markdown file's view page and the frame it is drawn in (`frame/main.ts`).
 *
 * The frame draws text nobody vouches for, so it has no origin and no network, and everything it says is read as if a
 * stranger said it: `readFrameMessage` takes only the shapes below, and the page trusts nothing else in a message.
 */

/** The longest address the page reads off the frame: far past any a file would hold. */
const MAX_ADDRESS_LENGTH = 8192;

/** The page's look: its theme's value for each name the frame's styles use (`theme.ts`). */
export type ThemeValues = Readonly<Record<string, string>>;

/** Why the page hands the frame no bytes for a picture: it is on the web (or leads nowhere the page reads), it isn't
 *  there, its name isn't a picture's, it is past the most the page reads (`pictures.ts`), or it could not be read. */
export type PictureRefusal = "elsewhere" | "missing" | "not-a-picture" | "too-large" | "unreadable";

/** Frame to page. */
export type FrameMessage =
  /** The frame's bootstrap listens for the viewer's code. */
  | { type: "booted" }
  /** The viewer's code runs and waits for the document. */
  | { type: "ready" }
  /** The document is drawn. */
  | { type: "shown" }
  /** The document could not be drawn. */
  | { type: "failed" }
  /** A link to somewhere outside the document was followed: its address as the file wrote it. */
  | { type: "link"; href: string; isNewWindow: boolean }
  /** The bytes of a picture the document shows, by its address as the file wrote it; answered with the same `id`. */
  | { type: "picture"; id: number; source: string };

/** Page to frame. */
export type PageMessage =
  /** The viewer's code, which the bootstrap runs. */
  | { type: "code"; code: string }
  | { type: "theme"; values: ThemeValues }
  /** The document to draw, and the fragment of it to show first (as the page's address spells it; "" for none). */
  | { type: "render"; text: string; fragment: string }
  /** A picture's bytes, and its kind as the server named it ("" for none). */
  | { type: "picture-data"; id: number; bytes: ArrayBuffer; mediaType: string }
  | { type: "picture-refused"; id: number; refusal: PictureRefusal };

function isWholeNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

/** A message from the frame, if it is one of the frame's; null for anything else. */
export function readFrameMessage(data: unknown): FrameMessage | null {
  if (data === null || typeof data !== "object") return null;
  const message = data as Record<string, unknown>;
  switch (message.type) {
    case "booted":
    case "ready":
    case "shown":
    case "failed":
      return { type: message.type };
    case "link": {
      const { href, isNewWindow } = message;
      const isLink = typeof href === "string" && href.length <= MAX_ADDRESS_LENGTH && typeof isNewWindow === "boolean";
      return isLink ? { type: "link", href, isNewWindow } : null;
    }
    case "picture": {
      const { id, source } = message;
      const isPicture = isWholeNumber(id) && typeof source === "string" && source.length <= MAX_ADDRESS_LENGTH;
      return isPicture ? { type: "picture", id, source } : null;
    }
    default:
      return null;
  }
}
