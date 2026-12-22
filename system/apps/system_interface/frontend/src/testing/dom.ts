/**
 * The DOM the shell's view tests need beyond jsdom: the library's polyfills (imported first, before
 * mithril reads the globals), whose ResizeObserver never reports, since the App view measures the
 * backdrop area through one; the tests size the backdrop through the store (``setBackdropSize``)
 * instead.
 */

import "@imbue/workspace-ui/src/testing/dom";
