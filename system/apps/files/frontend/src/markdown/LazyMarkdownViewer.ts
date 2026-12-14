/** The markdown view, its code loaded only when a markdown file's page opens, as every viewer's is. */

import { lazyViewer } from "../viewerFrame/lazyViewer";
import type { MarkdownViewerAttrs } from "./MarkdownViewer";

export const LazyMarkdownViewer = lazyViewer<MarkdownViewerAttrs>(
  () => import("./MarkdownViewer").then((module) => module.MarkdownViewer),
  "the markdown viewer",
);
