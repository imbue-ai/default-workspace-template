/**
 * A markdown file's view page body: the file drawn in a frame of its own (`frame/main.ts`), in the page's own look.
 *
 * Why a frame with no origin and no network (`viewerFrame/`): a markdown file is text nobody vouches for (an agent may
 * have fetched it from the web), drawing it means turning it into HTML, and the Files origin can read, change and
 * delete the whole workspace. So this page alone talks to the Files server and follows links (`session.ts`), and the
 * frame gets the file's text, the page's look, and the bytes of the pictures it shows, by message.
 */

import m from "mithril";

import { nameOf } from "../models/paths";
import { followLink } from "../viewerFrame/followLink";
import { frameCodeOf, ViewerFrame } from "../viewerFrame/ViewerFrame";
import { markdownFramePolicyOf } from "./framePolicy";
import { readFrameMessage } from "./protocol";
import { MarkdownSession } from "./session";
import { themeValuesOf, watchTheme } from "./theme";
import viewerCodeUrl from "./frame/main.ts?worker&url";

export interface MarkdownViewerAttrs {
  path: string;
  /** The file's text, which the page has read. */
  text: string;
}

function failedView(message: string): m.Vnode {
  return m(
    "div.files-markdown-failed",
    { class: "flex h-full flex-col items-center justify-center gap-1 overflow-auto bg-surface-page p-6 text-center" },
    [
      m("div", { class: "type-label text-content-secondary" }, "Can't show this file formatted"),
      m("div", { class: "type-caption text-content-faint" }, `${message} Edit shows its text.`),
    ],
  );
}

export function MarkdownViewer(): m.Component<MarkdownViewerAttrs> {
  let session: MarkdownSession | null = null;
  let frame: ViewerFrame | null = null;
  let stopWatchingTheme: (() => void) | null = null;

  return {
    oninit({ attrs }) {
      frame = new ViewerFrame({
        title: nameOf(attrs.path),
        className: "files-markdown-frame absolute inset-0 h-full w-full border-0",
        policyOf: markdownFramePolicyOf,
        loadCode: () => frameCodeOf(viewerCodeUrl, "Couldn't load the markdown viewer"),
        onMessage: (data) => {
          const message = readFrameMessage(data);
          if (message !== null) void session?.receive(message);
        },
        onCodeFailed: (error) => session?.codeFailed(error),
        onLeft: () => session?.frameLeft(),
      });
      session = new MarkdownSession({
        path: attrs.path,
        text: attrs.text,
        origin: window.location.origin,
        fragment: window.location.hash.slice(1),
        send: (message, transfer) => frame?.post(message, transfer),
        theme: () => themeValuesOf(document),
        fetch: (url, init) => fetch(url, init),
        followLink,
        onChange: () => m.redraw(),
      });
      stopWatchingTheme = watchTheme(document, (values) => session?.themeChanged(values));
    },
    onremove() {
      stopWatchingTheme?.();
      frame?.dispose();
    },
    view() {
      if (session === null) return null;
      const state = session.state;
      if (state.status === "failed") return failedView(state.message);
      return m("div.files-markdown-viewer", { class: "relative h-full bg-surface-raised" }, [
        m("div.files-markdown-stage", {
          class: "absolute inset-0",
          oncreate: ({ dom }: m.VnodeDOM) => frame?.mount(dom),
          onremove: () => frame?.unmount(),
        }),
        state.status === "loading"
          ? m("div", { class: "absolute inset-0 flex items-center justify-center" }, m("div.spinner"))
          : null,
      ]);
    },
  };
}
