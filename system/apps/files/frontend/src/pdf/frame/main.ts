/**
 * The PDF viewer inside its frame (see `frameDocument.ts`): PDF.js's core and its viewer components, drawing the
 * document the page sends as pages scrolled through one after another, each drawn as it comes into view, with its
 * text selectable and its links live.
 *
 * It runs with no origin and no network, so it asks the page for every range of the file and every one of PDF.js's
 * own files it needs (`protocol.ts`), and it never runs a PDF's own JavaScript: nothing here sets up PDF.js's
 * scripting. A link inside the document moves within it; a link out of it goes to the page, which follows it as any
 * link in a workspace page is followed. The page draws the controls, so this only reports where the reader is and
 * takes the page's commands; the zoom gestures (a pinch, Ctrl+scroll) land here, so this handles them, as PDF.js's
 * own viewer does.
 *
 * Built by vite as a self-contained classic script (`PdfViewer.ts` imports it with `?worker&url`), which the
 * frame's bootstrap runs from a `blob:` URL. It is PDF.js's legacy build, which brings the newest JavaScript
 * built-ins PDF.js uses (`Math.sumPrecise`, for one, which it needs to load a PDF's own fonts) to a browser that
 * lacks them: a shared workspace is opened in any browser, a phone's included.
 */

import {
  AnnotationMode,
  PDFDataRangeTransport,
  PDFWorker,
  TouchManager,
  getDocument,
} from "pdfjs-dist/legacy/build/pdf.mjs";
import { EventBus, PDFLinkService, PDFViewer } from "pdfjs-dist/legacy/web/pdf_viewer.mjs";
import viewerStyles from "pdfjs-dist/legacy/web/pdf_viewer.css?inline";

import { failureReasonOf, RANGE_CHUNK_BYTES, type AssetKind, type FrameMessage, type PageMessage } from "../protocol";
import frameStyles from "./frame.css?inline";

/** How long after a zoom a page is drawn again at its new size, shown stretched meanwhile: PDF.js's own viewer's. */
const ZOOM_DRAWING_DELAY_MS = 400;
/** How many pixels of a wheel's scroll make one zoom step, for a wheel that scrolls by pixels: PDF.js's own. */
const PIXELS_PER_ZOOM_STEP = 30;

function post(message: FrameMessage, transfer: Transferable[] = []): void {
  parent.postMessage(message, "*", transfer);
}

function addStyles(css: string): void {
  const style = document.createElement("style");
  style.textContent = css;
  document.head.append(style);
}

/** The files PDF.js reads for itself, each asked of the page; it reads them only when its worker cannot fetch. */
const pendingAssets = new Map<number, (bytes: ArrayBuffer | null) => void>();
let nextAssetId = 0;

class PageBinaryDataFactory {
  async fetch({ kind, filename }: { kind: AssetKind; filename: string }): Promise<Uint8Array> {
    const id = nextAssetId++;
    const bytes = await new Promise<ArrayBuffer | null>((resolve) => {
      pendingAssets.set(id, resolve);
      post({ type: "asset", id, kind, filename });
    });
    if (bytes === null) throw new Error(`PDF.js's ${filename} could not be read`);
    return new Uint8Array(bytes);
  }
}

class PageRangeTransport extends PDFDataRangeTransport {
  requestDataRange(begin: number, end: number): void {
    post({ type: "range", begin, end });
  }
}

addStyles(viewerStyles);
addStyles(frameStyles);
const container = document.createElement("div");
container.id = "viewerContainer";
const viewerElement = document.createElement("div");
viewerElement.className = "pdfViewer";
container.append(viewerElement);
document.body.append(container);

const eventBus = new EventBus();
const linkService = new PDFLinkService({ eventBus });
const viewer = new PDFViewer({
  container,
  viewer: viewerElement,
  eventBus,
  linkService,
  // Links and the appearance of every annotation, but no form fields to fill in: nothing here could save them.
  annotationMode: AnnotationMode.ENABLE,
  removePageBorders: true,
});
linkService.setViewer(viewer);

let transport: PageRangeTransport | null = null;

function reportView(): void {
  post({ type: "view", page: viewer.currentPageNumber, scale: viewer.currentScale });
}

eventBus.on("pagesinit", () => {
  viewer.currentScaleValue = "page-width";
  post({ type: "opened", pageCount: viewer.pagesCount });
  reportView();
});
eventBus.on("pagechanging", reportView);
eventBus.on("scalechanging", reportView);

// A document fitted to the frame's width stays fitted as the window is resized.
new ResizeObserver(() => {
  if (viewer.currentScaleValue === "page-width") viewer.currentScaleValue = "page-width";
}).observe(container);

async function open(message: Extract<PageMessage, { type: "open" }>): Promise<void> {
  const workerUrl = URL.createObjectURL(new Blob([message.worker], { type: "text/javascript" }));
  const worker = PDFWorker.create({ port: new Worker(workerUrl) });
  const initial = new Uint8Array(message.initial);
  const isWhole = initial.byteLength === message.length;
  transport = isWhole ? null : new PageRangeTransport(message.length, initial);
  const loadingTask = getDocument({
    ...(transport === null ? { data: initial } : { range: transport }),
    worker,
    rangeChunkSize: RANGE_CHUNK_BYTES,
    // Read only the ranges the pages in view need, not the rest of the file behind them.
    disableAutoFetch: true,
    disableStream: true,
    useWorkerFetch: false,
    BinaryDataFactory: PageBinaryDataFactory,
  });
  try {
    const pdf = await loadingTask.promise;
    viewer.setDocument(pdf);
    linkService.setDocument(pdf);
  } catch (error) {
    post({ type: "failed", reason: failureReasonOf(error) });
  }
}

function zoom(direction: "in" | "out" | "page-width"): void {
  if (direction === "page-width") viewer.currentScaleValue = "page-width";
  else viewer.updateScale({ steps: direction === "in" ? 1 : -1, drawingDelay: ZOOM_DRAWING_DELAY_MS });
}

addEventListener("message", (event: MessageEvent) => {
  if (event.source !== parent) return;
  const message = event.data as PageMessage;
  switch (message.type) {
    case "open":
      void open(message);
      return;
    case "range-data":
      transport?.onDataRange(message.begin, new Uint8Array(message.bytes));
      return;
    case "asset-data":
      pendingAssets.get(message.id)?.(message.bytes);
      pendingAssets.delete(message.id);
      return;
    case "zoom":
      zoom(message.zoom);
      return;
    case "page":
      linkService.goToPage(message.page);
      return;
  }
});

/*
 * Zoom gestures. Updating the scale rounds it to hundredths, so each gesture keeps the part of its factor a
 * rounding dropped and the part of a step it has not yet made, and adds them to what comes next, as PDF.js's own
 * viewer does.
 */
let unusedFactor = 1;
let unusedSteps = 0;

function accumulatedFactor(factor: number): number {
  const previous = viewer.currentScale;
  const target = previous * factor * unusedFactor;
  const scale = Math.round(target * 100) / 100;
  unusedFactor = target / scale;
  return scale / previous;
}

function accumulatedSteps(steps: number): number {
  const total = unusedSteps + steps;
  const whole = Math.trunc(total);
  unusedSteps = total - whole;
  return whole;
}

// A trackpad pinch reaches a page as a wheel with Ctrl held and small, smooth deltas, and zooms by its own amount; a
// mouse wheel with Ctrl held zooms in steps.
container.addEventListener(
  "wheel",
  (event: WheelEvent) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    const origin: [number, number] = [event.clientX, event.clientY];
    const factor = Math.exp(-event.deltaY / 100);
    const isPinch =
      event.deltaMode === WheelEvent.DOM_DELTA_PIXEL && event.deltaX === 0 && Math.abs(factor - 1) < 0.05;
    if (isPinch) {
      viewer.updateScale({ scaleFactor: accumulatedFactor(factor), origin, drawingDelay: ZOOM_DRAWING_DELAY_MS });
      return;
    }
    const steps =
      event.deltaMode === WheelEvent.DOM_DELTA_PIXEL
        ? accumulatedSteps(-event.deltaY / PIXELS_PER_ZOOM_STEP)
        : -Math.sign(event.deltaY);
    if (steps !== 0) viewer.updateScale({ steps, origin, drawingDelay: ZOOM_DRAWING_DELAY_MS });
  },
  { passive: false },
);

new TouchManager({
  container,
  onPinching: (origin: [number, number], previousDistance: number, distance: number) => {
    viewer.updateScale({
      scaleFactor: accumulatedFactor(distance / previousDistance),
      origin,
      drawingDelay: ZOOM_DRAWING_DELAY_MS,
    });
  },
  onPinchEnd: () => {
    unusedFactor = 1;
  },
  onPanning: (dx: number, dy: number) => viewer.panBy(dx, dy),
  signal: new AbortController().signal,
});

/*
 * Links. One within the document (`#...`) PDF.js follows itself. One out of it goes to the page, never loaded here:
 * the frame would leave the viewer for it, and could not reach it anyway.
 */
function onLinkClick(event: MouseEvent): void {
  const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(link instanceof HTMLAnchorElement)) return;
  const isInDocument = (link.getAttribute("href") ?? "").startsWith("#");
  if (isInDocument && event.type === "click") return;
  event.preventDefault();
  if (isInDocument || (event.type === "auxclick" && event.button !== 1)) return;
  const isNewWindow = event.type === "auxclick" || event.metaKey || event.ctrlKey || event.shiftKey;
  post({ type: "link", url: link.href, isNewWindow });
}
document.addEventListener("click", onLinkClick, true);
document.addEventListener("auxclick", onLinkClick, true);

// A file dropped here would load in the frame in place of the viewer.
for (const type of ["dragover", "drop"]) document.addEventListener(type, (event) => event.preventDefault());

post({ type: "ready" });
