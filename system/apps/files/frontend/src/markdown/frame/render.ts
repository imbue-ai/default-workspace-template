/**
 * A markdown file's text as its frame draws it (`main.ts`): parsed as GitHub-flavoured markdown by marked, every
 * element and attribute of the result checked by DOMPurify, then readied for a frame that has no network: each
 * picture's source is taken off for the page to read and hand back (`images`), and each heading carries an id a link
 * to it can find.
 *
 * Nothing a file says runs: DOMPurify keeps no script, handler or `javascript:` address, and the frame's policy would
 * run none anyway. The ids and names a file gives carry GitHub's `user-content-` prefix, as the headings' do, so none
 * can stand in for one of the frame's own globals (an element with the id `addEventListener` would). And only the
 * file's HTML links keep an address, which the frame hands the page rather than follow: an SVG or MathML link, or an
 * image map's area, would take the frame itself elsewhere when clicked.
 */

import DOMPurify from "dompurify";
import { Marked } from "marked";

export interface RenderedImage {
  readonly element: HTMLImageElement;
  /** The picture's address as the file wrote it. */
  readonly source: string;
}

export interface Rendered {
  readonly fragment: DocumentFragment;
  /** The pictures whose bytes the page is to read, in the order they appear. */
  readonly images: readonly RenderedImage[];
}

const ID_PREFIX = "user-content-";

const marked = new Marked({ gfm: true });

/** Every scheme but those that run script or carry their own content (`javascript:`, `vbscript:`, `data:`), so a
 *  `file:` link or a custom scheme's (`slack:`) reaches the page with its address; DOMPurify lets a picture alone be
 *  `data:`. */
const ALLOWED_URI_REGEXP =
  /^(?:(?:(?:f|ht)tps?|file|mailto|tel|callto|sms|cid|xmpp|matrix):|[^a-z]|[a-z+.-]+(?:[^a-z+.:-]|$)|(?!(?:javascript|vbscript|data):)[a-z][a-z0-9+.-]*:)/i;

/** What a file's HTML may not hold beyond what DOMPurify already refuses: styles, which would restyle the viewer;
 *  forms and their controls, which nothing here could send; players and picture sources, which would load what the
 *  page never hands the frame; and image maps, whose areas are links of their own. */
const FORBID_TAGS = [
  "style",
  "form",
  "button",
  "select",
  "option",
  "textarea",
  "video",
  "audio",
  "source",
  "track",
  "picture",
  "map",
  "area",
];
const FORBID_ATTR = ["style", "srcset", "background"];

/** YAML front matter: lines between `---` and `---` (or `...`) at the very start, which GitHub shows apart. */
const FRONT_MATTER = /^---[ \t]*\r?\n([\s\S]*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)/;

export function renderMarkdown(text: string): Rendered {
  const source = text.startsWith("﻿") ? text.slice(1) : text;
  const frontMatter = FRONT_MATTER.exec(source);
  const body = frontMatter === null ? source : source.slice(frontMatter[0].length);
  const fragment = DOMPurify.sanitize(marked.parse(body, { async: false }), {
    RETURN_DOM_FRAGMENT: true,
    ALLOWED_URI_REGEXP,
    FORBID_TAGS,
    FORBID_ATTR,
    SANITIZE_NAMED_PROPS: true,
  });
  if (frontMatter !== null) fragment.prepend(frontMatterBlock(fragment.ownerDocument, frontMatter[1]));
  keepAddressesOnHtmlLinks(fragment);
  nameHeadings(fragment);
  markTaskLists(fragment);
  return { fragment, images: takeImageSources(fragment) };
}

function frontMatterBlock(owner: Document, text: string): HTMLElement {
  const block = owner.createElement("pre");
  block.className = "markdown-front-matter";
  const code = owner.createElement("code");
  code.textContent = text;
  block.append(code);
  return block;
}

const HTML_NAMESPACE = "http://www.w3.org/1999/xhtml";

/** Take the address off everything but an HTML link: an `href` in any namespace (`xlink:href` too). */
function keepAddressesOnHtmlLinks(root: DocumentFragment): void {
  for (const element of Array.from(root.querySelectorAll("*"))) {
    if (element.namespaceURI === HTML_NAMESPACE && element.localName === "a") continue;
    for (const attribute of Array.from(element.attributes)) {
      if (attribute.localName === "href") element.removeAttributeNode(attribute);
    }
  }
}

/** GitHub's slug of a heading: lower case, its punctuation and symbols dropped, each space a hyphen. */
function slugOf(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}\p{Pc} -]/gu, "")
    .replace(/ /g, "-");
}

/** Give each heading without an id its slug's, numbered from the second of the same slug on, as GitHub does. */
function nameHeadings(root: DocumentFragment): void {
  const taken = new Set(Array.from(root.querySelectorAll("[id]"), (element) => element.id));
  for (const heading of Array.from(root.querySelectorAll("h1, h2, h3, h4, h5, h6"))) {
    if (heading.id !== "") continue;
    const slug = slugOf(heading.textContent ?? "");
    let id = `${ID_PREFIX}${slug}`;
    for (let suffix = 1; taken.has(id); suffix += 1) id = `${ID_PREFIX}${slug}-${suffix}`;
    taken.add(id);
    heading.id = id;
  }
}

/** Mark the items of a task list, and leave every box as the file ticked it: nothing here could save a change. */
function markTaskLists(root: DocumentFragment): void {
  for (const box of Array.from(root.querySelectorAll("input"))) {
    box.disabled = true;
    const item = box.closest("li");
    if (box.type !== "checkbox" || item === null || item.querySelector("input") !== box) continue;
    item.classList.add("task-list-item");
    item.parentElement?.classList.add("contains-task-list");
  }
}

/** Take each picture's source off, but a `data:` one, which holds its own bytes. */
function takeImageSources(root: DocumentFragment): RenderedImage[] {
  const images: RenderedImage[] = [];
  for (const element of Array.from(root.querySelectorAll("img"))) {
    const source = element.getAttribute("src");
    if (source === null || /^data:/i.test(source)) continue;
    element.removeAttribute("src");
    images.push({ element, source });
  }
  return images;
}
