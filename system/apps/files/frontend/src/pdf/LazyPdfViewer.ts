/** The PDF view, its code loaded only when a PDF's page opens: PDF.js and its viewer are many times the size of the
 *  rest of Files. */

import { lazyViewer } from "../viewerFrame/lazyViewer";
import type { PdfViewerAttrs } from "./PdfViewer";

export const LazyPdfViewer = lazyViewer<PdfViewerAttrs>(
  () => import("./PdfViewer").then((module) => module.PdfViewer),
  "the PDF viewer",
);
