/**
 * A PDF's view page body: the PDF drawn by PDF.js in a frame of its own (`frame/main.ts`), under a bar of the
 * workspace's own controls.
 *
 * Why a frame: the browser's own PDF viewer does not run inside a sandboxed frame, and every Files page sits inside
 * two (Imbue Studio's and the shell's). Why one with no origin and no network (`viewerFrame/`): PDF.js parses bytes
 * nobody vouches for, and the Files origin can read, change and delete the whole workspace. So this page alone talks
 * to the Files server (`session.ts`), and the frame gets everything by message.
 */

import m from "mithril";

import { Button } from "@imbue/workspace-ui/src/components/Button";
import { hoverTooltipAttrs } from "@imbue/workspace-ui/src/components/hoverTooltip";

import { nameOf } from "../models/paths";
import { FileIcon } from "../views/FileIcon";
import { iconButton } from "../views/iconButton";
import { followLink } from "../viewerFrame/followLink";
import { frameCodeOf, ViewerFrame } from "../viewerFrame/ViewerFrame";
import { pdfFramePolicyOf } from "./framePolicy";
import { readFrameMessage, type FailureReason } from "./protocol";
import { PdfSession, type PdfViewState } from "./session";
import viewerCodeUrl from "./frame/main.ts?worker&url";
import workerCodeUrl from "./frame/worker.ts?worker&url";

export interface PdfViewerAttrs {
  path: string;
  /** Download the file, as the page's own Download does. */
  onDownload(): void;
}

const FAILURE_WORDS: Record<FailureReason, string> = {
  unreadable: "It may be damaged, or not a PDF.",
  password: "It's protected by a password.",
};

function failedView(state: Extract<PdfViewState, { status: "failed" }>, attrs: PdfViewerAttrs): m.Vnode {
  const name = nameOf(attrs.path);
  return m(
    "div.files-pdf-failed",
    { class: "flex h-full flex-col items-center justify-center gap-3 overflow-auto bg-surface p-6 text-center" },
    [
      m(FileIcon, {
        entry: { name, path: attrs.path, isFolder: false, isSymlink: false, size: 0, mtime: 0 },
        size: 128,
      }),
      m("div", { class: "type-label text-content-subtle" }, "Can't show this PDF"),
      m(
        "div",
        { class: "type-caption text-content-subtlest" },
        state.reason === "read" ? state.message : FAILURE_WORDS[state.reason],
      ),
      m(Button, { sm: true, extra: "mt-2", "data-action": "download-pdf", onclick: attrs.onDownload }, "Download"),
    ],
  );
}

export function PdfViewer(): m.Component<PdfViewerAttrs> {
  let session: PdfSession | null = null;
  let frame: ViewerFrame | null = null;
  /** What is typed into the page field, until it is entered or left. */
  let pageDraft: string | null = null;

  const enterPage = (): void => {
    const page = Number.parseInt(pageDraft ?? "", 10);
    pageDraft = null;
    if (!Number.isNaN(page)) session?.goToPage(page);
  };

  const toolbar = (open: PdfSession, state: Extract<PdfViewState, { status: "open" }>): m.Vnode => {
    const percent = `${Math.round(state.scale * 100)}%`;
    return m(
      "div.files-pdf-toolbar",
      { class: "flex shrink-0 items-center gap-1 border-t border-border-subtle bg-surface-raised px-3 py-1" },
      [
        m("input.files-pdf-page-input", {
          // A toolbar's compact field, as Files' rename field is: the shared text field is a form's.
          class:
            "h-7 w-12 rounded-md border border-border bg-surface-raised px-1 text-center type-body " +
            "text-content tabular-nums outline-none focus-visible:border-border-selected",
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
          { class: "ml-1 whitespace-nowrap type-caption text-content-subtle" },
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
      frame = new ViewerFrame({
        title: nameOf(attrs.path),
        className: "files-pdf-frame absolute inset-0 h-full w-full border-0",
        policyOf: pdfFramePolicyOf,
        loadCode: () => frameCodeOf(viewerCodeUrl, "Couldn't load the PDF viewer"),
        onMessage: (data) => {
          const message = readFrameMessage(data);
          if (message !== null) void session?.receive(message);
        },
        onCodeFailed: (error) => session?.codeFailed(error),
        onLeft: () => session?.frameLeft(),
      });
      session = new PdfSession({
        path: attrs.path,
        send: (message, transfer) => frame?.post(message, transfer),
        loadWorkerCode: () => frameCodeOf(workerCodeUrl, "Couldn't load the PDF viewer"),
        fetch: (url, init) => fetch(url, init),
        followLink,
        onChange: () => m.redraw(),
      });
    },
    onremove() {
      frame?.dispose();
    },
    view({ attrs }) {
      if (session === null) return null;
      const state = session.state;
      if (state.status === "failed") return failedView(state, attrs);
      return m("div.files-pdf-viewer", { class: "flex h-full min-h-0 flex-col" }, [
        state.status === "open" ? toolbar(session, state) : null,
        m("div", { class: "relative min-h-0 flex-1 bg-surface" }, [
          m("div.files-pdf-stage", {
            class: "absolute inset-0",
            oncreate: ({ dom }: m.VnodeDOM) => frame?.mount(dom),
            onremove: () => frame?.unmount(),
          }),
          state.status === "loading"
            ? m("div", { class: "absolute inset-0 flex items-center justify-center" }, m("div.spinner"))
            : null,
        ]),
      ]);
    },
  };
}
