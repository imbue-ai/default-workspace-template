/**
 * A PDF's view page body: the PDF drawn by PDF.js in a frame of its own (`frame/main.ts`), under a bar of the
 * workspace's own controls: the page most in view, a field to jump to a page, the page count, and the zoom.
 *
 * Why a frame: the browser's own PDF viewer does not run inside a sandboxed frame, and every Files page sits inside
 * two (Imbue Studio's and the shell's). Why one with no origin and no network (`frameDocument.ts`): PDF.js parses
 * bytes nobody vouches for, and the Files origin can read, change and delete the whole workspace. So this page alone
 * talks to the Files server (`session.ts`), and the frame gets everything by message.
 *
 * A PDF that cannot be shown (damaged, protected by a password, or unreadable from the server) says so, and offers
 * Download as "No preview available" does.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";

import { failureOf } from "../models/server";
import { nameOf } from "../models/paths";
import { FileIcon } from "../views/FileIcon";
import { iconButton } from "../views/iconButton";
import { frameDocumentOf } from "./frameDocument";
import { readFrameMessage } from "./protocol";
import { PdfSession, type PdfViewState } from "./session";
import viewerCodeUrl from "./frame/main.ts?worker&url";
import workerCodeUrl from "./frame/worker.ts?worker&url";

export interface PdfViewerAttrs {
  path: string;
  /** Download the file, as the page's own Download does. */
  onDownload(): void;
}

/** The viewer's code and PDF.js's worker, each read once a page, as the text the frame runs. */
const codeTexts = new Map<string, Promise<string>>();

function codeOf(url: string): Promise<string> {
  let text = codeTexts.get(url);
  if (text === undefined) {
    text = fetch(url).then(async (response) => {
      if (!response.ok) throw await failureOf(response, "Couldn't load the PDF viewer");
      return response.text();
    });
    codeTexts.set(url, text);
  }
  return text;
}

/** Follow a link out of the document as a click on a link of this page is followed: framed by the shell, the app
 *  contract's link rule (`app_contract.ts`) hands it to the shell; on its own, the browser follows it. */
function followLink(url: string, isNewWindow: boolean): void {
  const link = document.createElement("a");
  link.href = url;
  link.rel = "noopener noreferrer";
  if (isNewWindow) link.target = "_blank";
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
}

function randomNonce(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

const FAILURE_WORDS: Record<"unreadable" | "password", string> = {
  unreadable: "It may be damaged, or not a PDF.",
  password: "It's protected by a password.",
};

function failedView(state: Extract<PdfViewState, { status: "failed" }>, attrs: PdfViewerAttrs): m.Vnode {
  const name = nameOf(attrs.path);
  return m(
    "div.files-pdf-failed",
    { class: "flex h-full flex-col items-center justify-center gap-3 overflow-auto bg-page p-6 text-center" },
    [
      m(FileIcon, {
        entry: { name, path: attrs.path, isFolder: false, isSymlink: false, size: 0, mtime: 0 },
        size: 128,
      }),
      m("div", { class: "type-label text-secondary" }, "Can't show this PDF"),
      m(
        "div",
        { class: "type-helper text-faint" },
        state.reason === "read" ? state.message : FAILURE_WORDS[state.reason],
      ),
      m(Button, { sm: true, extra: "mt-2", "data-action": "download-pdf", onclick: attrs.onDownload }, "Download"),
    ],
  );
}

export function PdfViewer(): m.Component<PdfViewerAttrs> {
  let session: PdfSession | null = null;
  let frame: HTMLIFrameElement | null = null;
  /** What is typed into the page field, until it is entered or left. */
  let pageDraft: string | null = null;

  const onMessage = (event: MessageEvent): void => {
    if (frame === null || event.source !== frame.contentWindow) return;
    const message = readFrameMessage(event.data);
    if (message !== null) void session?.receive(message);
  };

  /** Make the frame, its sandbox set before its document loads, in a host the view never fills itself. */
  const mountFrame = ({ dom }: m.VnodeDOM): void => {
    const iframe = document.createElement("iframe");
    iframe.className = "files-pdf-frame absolute inset-0 h-full w-full border-0";
    iframe.title = "PDF";
    iframe.setAttribute("sandbox", "allow-scripts");
    iframe.srcdoc = frameDocumentOf(randomNonce());
    let loads = 0;
    iframe.addEventListener("load", () => {
      loads += 1;
      if (loads > 1) {
        frame = null;
        session?.frameLeft();
      }
    });
    frame = iframe;
    dom.append(iframe);
  };

  const enterPage = (): void => {
    const page = Number.parseInt(pageDraft ?? "", 10);
    pageDraft = null;
    if (!Number.isNaN(page)) session?.goToPage(page);
  };

  const toolbar = (open: PdfSession, state: Extract<PdfViewState, { status: "open" }>): m.Vnode => {
    const percent = `${Math.round(state.scale * 100)}%`;
    return m(
      "div.files-pdf-toolbar",
      { class: "flex shrink-0 items-center gap-1 border-t border-subtle bg-surface px-3 py-1" },
      [
        m("input.files-pdf-page-input", {
          // A toolbar's compact field, as Files' rename field is: the shared text field is a form's.
          class:
            "h-7 w-12 rounded-md border border-default bg-surface px-1 text-center text-(length:--font-size-row) " +
            "text-primary tabular-nums outline-none focus-visible:border-accent",
          "aria-label": "Page",
          inputmode: "numeric",
          value: pageDraft ?? String(state.page),
          oninput: (event: InputEvent) => {
            pageDraft = (event.target as HTMLInputElement).value;
          },
          onkeydown: (event: KeyboardEvent) => {
            if (event.key === "Enter") enterPage();
            else if (event.key === "Escape") (event.target as HTMLInputElement).blur();
          },
          onblur: () => {
            pageDraft = null;
          },
        }),
        m(
          "span.files-pdf-page-count",
          { class: "ml-1 whitespace-nowrap type-helper text-secondary" },
          `of ${state.pageCount}`,
        ),
        m("div", { class: "flex-1" }),
        iconButton("Zoom out", "minus", { "data-action": "zoom-out", onclick: () => open.zoom("out") }),
        m(
          Button,
          {
            variant: "ghost",
            sm: true,
            extra: "min-w-14 tabular-nums",
            "data-action": "fit-width",
            "aria-label": `Fit to width (now ${percent})`,
            ...hoverTooltipAttrs("Fit to width"),
            onclick: () => open.zoom("page-width"),
          },
          percent,
        ),
        iconButton("Zoom in", "plus", { "data-action": "zoom-in", onclick: () => open.zoom("in") }),
      ],
    );
  };

  return {
    oninit({ attrs }) {
      session = new PdfSession({
        path: attrs.path,
        send: (message, transfer) => frame?.contentWindow?.postMessage(message, "*", transfer),
        loadCode: (which) => codeOf(which === "viewer" ? viewerCodeUrl : workerCodeUrl),
        fetch: (url, init) => fetch(url, init),
        followLink,
        onChange: () => m.redraw(),
      });
      window.addEventListener("message", onMessage);
    },
    onremove() {
      window.removeEventListener("message", onMessage);
      frame = null;
    },
    view({ attrs }) {
      if (session === null) return null;
      const state = session.state;
      if (state.status === "failed") return failedView(state, attrs);
      return m("div.files-pdf-viewer", { class: "flex h-full min-h-0 flex-col" }, [
        state.status === "open" ? toolbar(session, state) : null,
        m("div", { class: "relative min-h-0 flex-1 bg-page" }, [
          m("div.files-pdf-stage", {
            class: "absolute inset-0",
            oncreate: mountFrame,
            onremove: () => {
              frame = null;
            },
          }),
          state.status === "loading"
            ? m("div", { class: "absolute inset-0 flex items-center justify-center" }, m("div.spinner"))
            : null,
        ]),
      ]);
    },
  };
}
