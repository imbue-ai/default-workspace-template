/**
 * A memory's saved file in its native format: its front matter's fields as written, and its markdown body parsed by
 * marked (GitHub-flavoured, as Files renders markdown) with every element and attribute checked by DOMPurify, so
 * nothing the file says runs or loads: no script, handler, `javascript:` address, style, form or picture.
 */

import DOMPurify from "dompurify";
import { Marked } from "marked";

export interface RenderedFile {
  /** The front matter's lines between its `---` fences, as written; null for a file without one. */
  frontMatter: string | null;
  /** The body as sanitized HTML. */
  bodyHtml: string;
}

const marked = new Marked({ gfm: true });

/** YAML front matter: lines between `---` and `---` (or `...`) at the very start, as Files reads it. */
const FRONT_MATTER = /^---[ \t]*\r?\n([\s\S]*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)/;

/** Beyond what DOMPurify refuses: styles, which would restyle the page; forms and their controls; anything that
 *  would load from elsewhere when shown; and SVG and MathML whole, whose pictures and links the page cannot vet. */
const FORBID_TAGS = [
  "svg",
  "math",
  "style",
  "form",
  "button",
  "input",
  "select",
  "option",
  "textarea",
  "img",
  "picture",
  "video",
  "audio",
  "source",
  "track",
  "iframe",
];
const FORBID_ATTR = ["style", "srcset", "background"];

export function renderSavedFile(raw: string): RenderedFile {
  const frontMatter = FRONT_MATTER.exec(raw);
  const body = frontMatter === null ? raw : raw.slice(frontMatter[0].length);
  const bodyHtml = DOMPurify.sanitize(marked.parse(body, { async: false }), {
    FORBID_TAGS,
    FORBID_ATTR,
    SANITIZE_NAMED_PROPS: true,
  });
  return { frontMatter: frontMatter === null ? null : frontMatter[1], bodyHtml };
}
