/**
 * PDF.js's worker, which parses the document. The PDF frame has no origin, and Chromium starts no module worker
 * from a `blob:` URL there, so the build makes this a classic script (vite's default worker format), which the frame
 * starts from the code the page hands it. PDF.js's worker answers its own port as soon as it is evaluated. It is
 * the legacy build, as the viewer is (see `main.ts`).
 */

import "pdfjs-dist/legacy/build/pdf.worker.mjs";
