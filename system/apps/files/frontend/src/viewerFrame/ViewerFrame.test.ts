// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { ViewerFrame } from "./ViewerFrame";

function mountedFrame() {
  const onMessage = vi.fn();
  const onLeft = vi.fn();
  const viewer = new ViewerFrame({
    title: "notes.md",
    className: "files-test-frame",
    policyOf: (nonce) => `default-src 'none'; script-src 'nonce-${nonce}'`,
    onMessage,
    onLeft,
  });
  const host = document.createElement("div");
  document.body.append(host);
  viewer.mount(host);
  const frame = host.querySelector("iframe");
  if (frame === null) throw new Error("no frame was made");
  return { viewer, frame, onMessage, onLeft };
}

function said(source: MessageEventSource | null, data: unknown): void {
  window.dispatchEvent(new MessageEvent("message", { data, source }));
}

describe("a viewer frame", () => {
  afterEach(() => {
    document.body.replaceChildren();
  });

  it("is sandboxed to scripts alone, titled, and given a document under its policy", () => {
    const { frame } = mountedFrame();
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(frame.title).toBe("notes.md");
    expect(frame.className).toBe("files-test-frame");
    const nonce = /<script nonce="([0-9a-f]{32})">/.exec(frame.srcdoc)?.[1];
    expect(nonce).toBeDefined();
    expect(frame.srcdoc).toContain(`content="default-src 'none'; script-src 'nonce-${nonce}'"`);
  });

  it("gives each frame a nonce of its own", () => {
    const nonceOf = (frame: HTMLIFrameElement) => /<script nonce="([0-9a-f]{32})">/.exec(frame.srcdoc)?.[1];
    expect(nonceOf(mountedFrame().frame)).not.toBe(nonceOf(mountedFrame().frame));
  });

  it("hears its own frame, and nothing else", () => {
    const { frame, onMessage } = mountedFrame();
    said(frame.contentWindow, { type: "ready" });
    said(window, { type: "ready", from: "the page itself" });
    said(null, { type: "ready", from: "nowhere" });
    expect(onMessage.mock.calls).toEqual([[{ type: "ready" }]]);
  });

  it("posts to its frame", () => {
    const { viewer, frame } = mountedFrame();
    if (frame.contentWindow === null) throw new Error("the frame has no window");
    const posted = vi.spyOn(frame.contentWindow, "postMessage");
    const bytes = new ArrayBuffer(4);
    viewer.post({ type: "open" }, [bytes]);
    expect(posted).toHaveBeenCalledWith({ type: "open" }, "*", [bytes]);
  });

  it("takes a second document in its frame as the viewer's leaving, and hears that frame no more", () => {
    const { frame, onMessage, onLeft } = mountedFrame();
    const left = frame.contentWindow;
    frame.dispatchEvent(new Event("load"));
    expect(onLeft).not.toHaveBeenCalled();
    frame.dispatchEvent(new Event("load"));
    expect(onLeft).toHaveBeenCalledTimes(1);
    said(left, { type: "ready" });
    expect(onMessage).not.toHaveBeenCalled();
  });

  it("hears nothing once disposed", () => {
    const { viewer, frame, onMessage } = mountedFrame();
    viewer.dispose();
    said(frame.contentWindow, { type: "ready" });
    expect(onMessage).not.toHaveBeenCalled();
  });
});
