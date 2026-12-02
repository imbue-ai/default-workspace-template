/**
 * The markdown viewer inside its frame (see `viewerFrame/frameDocument.ts`): it draws the document the page sends
 * (`render.ts`) in the page's own look, with the pictures the page hands it (`pictures.ts`), follows a link within the
 * document itself, and hands every other link to the page, which alone may go anywhere: the frame has no origin and
 * no network.
 *
 * Built as a self-contained classic script, which the frame's bootstrap runs from a `blob:` URL.
 */

import { pagePort } from "../../viewerFrame/pagePort";
import type { FrameMessage, PageMessage, ThemeValues } from "../protocol";
import { FramePictures } from "./pictures";
import { renderMarkdown, type Rendered } from "./render";
import styles from "./markdown.css?inline";

const port = pagePort();

function post(message: FrameMessage): void {
  port.postMessage(message);
}

const pictures = new FramePictures({
  ask: (id, source) => post({ type: "picture", id, source }),
  urlOf: (blob) => URL.createObjectURL(blob),
  revoke: (url) => URL.revokeObjectURL(url),
});

const style = document.createElement("style");
style.textContent = styles;
document.head.append(style);
const article = document.createElement("article");
article.className = "markdown-body";
document.body.append(article);

function wear(values: ThemeValues): void {
  const root = document.documentElement.style;
  for (const [name, value] of Object.entries(values)) {
    if (value === "") root.removeProperty(name);
    else root.setProperty(name, value);
  }
}

/** The element a fragment names: a heading's id or an anchor's name, with GitHub's prefix or as written. */
function targetOf(fragment: string): Element | null {
  let name = fragment;
  try {
    name = decodeURIComponent(fragment);
  } catch {
    // A malformed escape names the fragment as it is.
  }
  return (
    document.getElementById(`user-content-${name}`) ??
    document.getElementById(name) ??
    document.getElementsByName(`user-content-${name}`).item(0)
  );
}

function goTo(fragment: string): void {
  if (fragment === "") window.scrollTo(0, 0);
  else targetOf(fragment)?.scrollIntoView();
}

function show(text: string, fragment: string): void {
  let rendered: Rendered;
  try {
    rendered = renderMarkdown(text);
  } catch {
    post({ type: "failed" });
    return;
  }
  article.replaceChildren(rendered.fragment);
  pictures.ask(rendered.images);
  post({ type: "shown" });
  if (fragment !== "") goTo(fragment);
}

port.addEventListener("message", (event: MessageEvent) => {
  const message = event.data as PageMessage;
  switch (message.type) {
    case "theme":
      wear(message.values);
      return;
    case "render":
      show(message.text, message.fragment);
      return;
    case "picture-data":
      pictures.show(message.id, message.bytes, message.mediaType);
      return;
    case "picture-refused":
      pictures.refuse(message.id, message.refusal);
      return;
  }
});
port.start();

/*
 * Links. No click on a link of any kind is followed here: the frame would leave the viewer for it. One within the
 * document (`#...`) moves within it; any other HTML link goes to the page, as the file wrote it (`render.ts` keeps an
 * address on no other kind of link).
 */
function onLinkClick(event: MouseEvent): void {
  if (event.type === "auxclick" && event.button !== 1) return;
  const link = event.target instanceof Element ? event.target.closest("a, area") : null;
  if (link === null) return;
  event.preventDefault();
  const href = link instanceof HTMLAnchorElement ? link.getAttribute("href") : null;
  if (href === null) return;
  if (href.startsWith("#")) {
    if (event.type === "click") goTo(href.slice(1));
    return;
  }
  const isNewWindow = event.type === "auxclick" || event.metaKey || event.ctrlKey || event.shiftKey;
  post({ type: "link", href, isNewWindow });
}
document.addEventListener("click", onLinkClick, true);
document.addEventListener("auxclick", onLinkClick, true);

// A file dropped here would load in the frame in place of the viewer.
for (const type of ["dragover", "drop"]) document.addEventListener(type, (event) => event.preventDefault());

post({ type: "ready" });
