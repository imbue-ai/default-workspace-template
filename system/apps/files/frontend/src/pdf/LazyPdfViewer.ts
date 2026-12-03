/**
 * The PDF view, its code loaded only when a PDF's page opens: PDF.js and its viewer are many times the size of the
 * rest of Files, so no other page of Files loads any of it.
 */

import m from "mithril";

import type { PdfViewerAttrs } from "./PdfViewer";

export function LazyPdfViewer(): m.Component<PdfViewerAttrs> {
  let viewer: m.ComponentTypes<PdfViewerAttrs> | null = null;
  let error: string | null = null;
  return {
    oninit() {
      import("./PdfViewer").then(
        (module) => {
          viewer = module.PdfViewer;
          m.redraw();
        },
        (reason: unknown) => {
          error = reason instanceof Error ? reason.message : String(reason);
          m.redraw();
        },
      );
    },
    view({ attrs }) {
      if (viewer !== null) return m(viewer, attrs);
      return m(
        "div",
        { class: "flex h-full items-center justify-center bg-surface-page p-6 text-center" },
        error === null
          ? m("div.spinner")
          : m("div", { class: "type-body text-danger-surface" }, `Couldn't load the PDF viewer: ${error}`),
      );
    },
  };
}
