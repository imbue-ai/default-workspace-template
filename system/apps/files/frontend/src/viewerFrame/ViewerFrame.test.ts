// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { ViewerFrame, type ViewerFrameOptions } from "./ViewerFrame";

/** Every port a test was handed, closed after it so none keeps the run alive. */
const ports: MessagePort[] = [];

function mountedFrame(options: Partial<ViewerFrameOptions> = {}) {
  const onMessage = vi.fn();
  const onLeft = vi.fn();
  const onCodeFailed = vi.fn();
  const viewer = new ViewerFrame({
    title: "notes.md",
    className: "files-test-frame",
    policyOf: (nonce) => `default-src 'none'; script-src 'nonce-${nonce}'`,
    loadCode: async () => "viewer code",
    onMessage,
    onCodeFailed,
    onLeft,
    ...options,
  });
  const host = document.createElement("div");
  document.body.append(host);
  viewer.mount(host);
  const frame = host.querySelector("iframe");
  if (frame === null || frame.contentWindow === null) throw new Error("no frame was made");
  // What the page hands the frame's window: nothing reaches a document in a test, so it is only kept.
  const handed = vi.spyOn(frame.contentWindow, "postMessage").mockImplementation(() => undefined);
  // The frame's own loads, as the browser fires them (the first is of the document the page gave it).
  const seen = { loads: 0 };
  frame.addEventListener("load", () => {
    seen.loads += 1;
  });
  return { viewer, frame, handed, seen, onMessage, onLeft, onCodeFailed };
}

function said(source: MessageEventSource | null, data: unknown): void {
  window.dispatchEvent(new MessageEvent("message", { data, source }));
}

/** Say, as the frame's bootstrap does, that it is listening; answer what it is handed in that same task, and the port
 *  it is handed, with all that comes on that port kept. */
function booted(frame: HTMLIFrameElement, handed: ReturnType<typeof mountedFrame>["handed"]) {
  said(frame.contentWindow, { type: "booted" });
  expect(handed).toHaveBeenCalledTimes(1);
  const [message, targetOrigin, transfer] = handed.mock.calls[0] as unknown as [unknown, string, Transferable[]];
  const port = transfer[0];
  if (!(port instanceof MessagePort)) throw new Error("the bootstrap was handed no port");
  ports.push(port);
  const heard: unknown[] = [];
  port.onmessage = (event: MessageEvent) => heard.push(event.data);
  return { message, targetOrigin, transfer, port, heard };
}

describe("a viewer frame", () => {
  afterEach(() => {
    for (const port of ports.splice(0)) port.close();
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

  it("hands its bootstrap a port the moment it is listening, and the viewer's code on that port", async () => {
    const { viewer, frame, handed } = mountedFrame();
    const { message, targetOrigin, transfer, heard } = booted(frame, handed);
    expect(message).toEqual({ type: "port" });
    expect(targetOrigin).toBe("*");
    expect(transfer).toHaveLength(1);
    await vi.waitFor(() => expect(heard).toEqual([{ type: "code", code: "viewer code" }]));
    viewer.dispose();
  });

  it("hears the viewer on its port, and nothing the frame says outside it once booted", async () => {
    const { viewer, frame, handed, onMessage } = mountedFrame();
    const { port } = booted(frame, handed);
    port.postMessage({ type: "ready" });
    await vi.waitFor(() => expect(onMessage).toHaveBeenCalledWith({ type: "ready" }));
    said(frame.contentWindow, { type: "ready", from: "the frame's window" });
    said(frame.contentWindow, { type: "booted" });
    expect(onMessage).toHaveBeenCalledTimes(1);
    expect(handed).toHaveBeenCalledTimes(1);
    viewer.dispose();
  });

  it("hears no bootstrap but its own frame's", async () => {
    const { frame, handed } = mountedFrame();
    said(window, { type: "booted" });
    said(null, { type: "booted" });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(handed).not.toHaveBeenCalled();
    expect(frame.isConnected).toBe(true);
  });

  it("posts to the viewer on its port, and nothing before the viewer has one", async () => {
    const { viewer, frame, handed } = mountedFrame();
    viewer.post({ type: "early" });
    const { heard } = booted(frame, handed);
    await vi.waitFor(() => expect(heard).toContainEqual({ type: "code", code: "viewer code" }));
    viewer.post({ type: "open" });
    await vi.waitFor(() => expect(heard).toContainEqual({ type: "open" }));
    expect(heard).toEqual([{ type: "code", code: "viewer code" }, { type: "open" }]);
    viewer.dispose();
  });

  it("says when the viewer's code cannot be loaded, and sends the frame no code", async () => {
    const failure = new Error("Couldn't load the viewer: gone");
    const { viewer, frame, handed, onCodeFailed } = mountedFrame({ loadCode: async () => Promise.reject(failure) });
    const { heard } = booted(frame, handed);
    await vi.waitFor(() => expect(onCodeFailed).toHaveBeenCalledWith(failure));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(heard).toEqual([]);
    viewer.dispose();
  });

  it("takes a second document in its frame as the viewer's leaving, and hears its port no more", async () => {
    const { frame, handed, seen, onMessage, onLeft } = mountedFrame();
    const { port } = booted(frame, handed);
    await vi.waitFor(() => expect(seen.loads).toBe(1));
    expect(onLeft).not.toHaveBeenCalled();
    frame.dispatchEvent(new Event("load"));
    expect(onLeft).toHaveBeenCalledTimes(1);
    port.postMessage({ type: "ready" });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onMessage).not.toHaveBeenCalled();
  });

  it("hears nothing once disposed", async () => {
    const { viewer, frame, handed, onMessage } = mountedFrame();
    const { port } = booted(frame, handed);
    viewer.dispose();
    port.postMessage({ type: "ready" });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onMessage).not.toHaveBeenCalled();
  });
});
