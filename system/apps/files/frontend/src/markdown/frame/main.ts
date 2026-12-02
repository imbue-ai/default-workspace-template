/**
 * The markdown viewer inside its frame (see `viewerFrame/frameDocument.ts`): it draws the document the page sends
 * (`render.ts`) in the page's own look, follows a link within the document itself, and hands every other link to the
 * page, which alone may go anywhere: the frame has no origin and no network.
 *
 * Built as a self-contained classic script, which the frame's bootstrap runs from a `blob:` URL.
 */

import type { FrameMessage, PageMessage, ThemeValues } from "../protocol";
import { renderMarkdown } from "./render";
import styles from "./markdown.css?inline";

function post(message: FrameMessage): void {
  parent.postMessage(message, "*");
}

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
  try {
    article.replaceChildren(renderMarkdown(text).fragment);
  } catch {
    post({ type: "failed" });
    return;
  }
  post({ type: "shown" });
  if (fragment !== "") goTo(fragment);
}

addEventListener("message", (event: MessageEvent) => {
  if (event.source !== parent) return;
  const message = event.data as PageMessage;
  switch (message.type) {
    case "theme":
      wear(message.values);
      return;
    case "render":
      show(message.text, message.fragment);
      return;
  }
});

/*
 * Links. One within the document (`#...`) moves within it here. Any other goes to the page, as the file wrote it,
 * and is never loaded here: the frame would leave the viewer for it, and could not reach it anyway.
 */
function onLinkClick(event: MouseEvent): void {
  if (event.type === "auxclick" && event.button !== 1) return;
  const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(link instanceof HTMLAnchorElement)) return;
  event.preventDefault();
  const href = link.getAttribute("href") ?? "";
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
