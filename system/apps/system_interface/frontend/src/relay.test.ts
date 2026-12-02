// @vitest-environment jsdom
//
// The child-frame boundary is about what a real browser event carries -- an origin, a
// source window, a payload -- so these tests dispatch real MessageEvents at a real (jsdom)
// window with real iframes for the panes, and stand in the chrome as a spy parent.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MAX_VOICE_ROUTES } from "@imbue/workspace-ui/src/voiceRoutes";
import {
  initEmbedderRelay,
  isWorkspaceFamilyOrigin,
  releaseVoiceOf,
  repeatEmbedderCapabilitiesTo,
  resetEmbedderRelayForTesting,
  sendToChildFrame,
  setChildFrameMessageHandler,
  setEmbedderAppMessageHandler,
} from "./relay";

// jsdom's location is http://localhost:3000, which carries no workspace coordinate, so the
// origin family here is that one host; the coordinate-bearing cases are unit-tested on
// isWorkspaceFamilyOrigin directly.
const SHELL_ORIGIN = window.location.origin;
const FOREIGN_ORIGIN = "https://evil.example";

function mountFrame(): HTMLIFrameElement {
  const iframe = document.createElement("iframe");
  document.body.appendChild(iframe);
  return iframe;
}

function frameWindow(frame: HTMLIFrameElement): Window {
  const paneWindow = frame.contentWindow;
  if (paneWindow === null) throw new Error("jsdom gave the pane iframe no contentWindow");
  return paneWindow;
}

function post(data: unknown, origin: string, source: unknown): void {
  window.dispatchEvent(new MessageEvent("message", { data, origin, source: source as Window }));
}

function framedUnderChrome(): { postMessage: ReturnType<typeof vi.fn> } {
  const chrome = { postMessage: vi.fn() };
  Object.defineProperty(window, "parent", { value: chrome, configurable: true });
  return chrome;
}

beforeEach(() => {
  resetEmbedderRelayForTesting();
  initEmbedderRelay();
});

afterEach(() => {
  resetEmbedderRelayForTesting();
  document.body.innerHTML = "";
  Object.defineProperty(window, "parent", { value: window, configurable: true });
});

describe("the origin the shell framed", () => {
  it("accepts a shell message from a frame's own origin off the family, and still refuses a third origin", () => {
    const handler = vi.fn();
    setChildFrameMessageHandler("shell:location", handler);
    const frame = mountFrame();
    frame.src = "http://127.0.0.1:7001/new";
    post({ type: "shell:location", path: "/x" }, "http://127.0.0.1:7001", frameWindow(frame));
    expect(handler).toHaveBeenCalledWith(frame, expect.objectContaining({ path: "/x" }));
    post({ type: "shell:location", path: "/y" }, FOREIGN_ORIGIN, frameWindow(frame));
    expect(handler).toHaveBeenCalledTimes(1);
  });
});

describe("isWorkspaceFamilyOrigin", () => {
  it("accepts an origin on the same workspace coordinate and refuses every other", () => {
    const shellHost = "system_interface-x7k9q2w1.host-0123456789abcdef0123456789abcdef.localhost:8421";
    expect(
      isWorkspaceFamilyOrigin("http://chat-ab12cd34.host-0123456789abcdef0123456789abcdef.localhost:8421", shellHost),
    ).toBe(true);
    expect(
      isWorkspaceFamilyOrigin("http://chat-ab12cd34.host-ffffffffffffffffffffffffffffffff.localhost:8421", shellHost),
    ).toBe(false);
    expect(isWorkspaceFamilyOrigin("https://evil.example", shellHost)).toBe(false);
    expect(isWorkspaceFamilyOrigin("null", shellHost)).toBe(false);
    expect(isWorkspaceFamilyOrigin("", shellHost)).toBe(false);
  });

  it("treats a host with no coordinate as its own family", () => {
    expect(isWorkspaceFamilyOrigin("http://127.0.0.1:8000", "127.0.0.1:8000")).toBe(true);
    expect(isWorkspaceFamilyOrigin("http://127.0.0.1:9000", "127.0.0.1:8000")).toBe(false);
  });
});

describe("the embedder relay", () => {
  it("forwards a minds: message from a child frame up to the chrome unchanged, and to no shell: handler", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    const shellHandler = vi.fn();
    setChildFrameMessageHandler("minds:open-request-modal", shellHandler);
    const message = { type: "minds:open-request-modal", requestId: "evt-1", extra: { nested: true } };

    post(message, SHELL_ORIGIN, frameWindow(frame));

    expect(chrome.postMessage).toHaveBeenCalledTimes(1);
    expect(chrome.postMessage).toHaveBeenCalledWith(message, "*");
    expect(shellHandler).not.toHaveBeenCalled();
  });

  it("drops a minds: message from a foreign origin, a stranger window, or a non-minds type", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();

    post({ type: "minds:open-help" }, FOREIGN_ORIGIN, frameWindow(frame));
    post({ type: "minds:open-help" }, SHELL_ORIGIN, {});
    post({ type: "ttyd-focus" }, SHELL_ORIGIN, frameWindow(frame));
    post("minds:open-help", SHELL_ORIGIN, frameWindow(frame));

    expect(chrome.postMessage).not.toHaveBeenCalled();
  });

  it("rebroadcasts a chrome message to every child frame unchanged", () => {
    const chrome = framedUnderChrome();
    const first = mountFrame();
    const second = mountFrame();
    const firstSpy = vi.spyOn(frameWindow(first), "postMessage");
    const secondSpy = vi.spyOn(frameWindow(second), "postMessage");
    const verdicts = {
      type: "minds:permission-resolutions",
      resolutions: [{ requestId: "evt-1", resolution: "granted" }],
    };

    post(verdicts, "https://chrome.example", chrome);

    expect(firstSpy).toHaveBeenCalledWith(verdicts, "*");
    expect(secondSpy).toHaveBeenCalledWith(verdicts, "*");
  });

  it("repeats what the chrome last said it can do to a frame created since, unchanged, and nothing before it said", () => {
    const chrome = framedUnderChrome();
    const early = mountFrame();
    const earlySpy = vi.spyOn(frameWindow(early), "postMessage");
    repeatEmbedderCapabilitiesTo(early);
    expect(earlySpy).not.toHaveBeenCalled();

    post({ type: "minds:embedder-capabilities", canPopOut: true }, "https://chrome.example", chrome);
    const said = { type: "minds:embedder-capabilities", canPopOut: false, declinesProviderRelay: true };
    post(said, "https://chrome.example", chrome);
    post({ type: "minds:immersive-changed", on: false }, "https://chrome.example", chrome);
    const late = mountFrame();
    const lateSpy = vi.spyOn(frameWindow(late), "postMessage");
    repeatEmbedderCapabilitiesTo(late);

    expect(lateSpy).toHaveBeenCalledExactlyOnceWith(said, "*");
  });

  it("hands a chrome message of a type the contract does not define to the app-message handler, beside the frames", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    const frameSpy = vi.spyOn(frameWindow(frame), "postMessage");
    const handler = vi.fn();
    setEmbedderAppMessageHandler(handler);
    const destination = { type: "minds:show-routine", routine_id: "inbox-digest" };

    post(destination, "https://chrome.example", chrome);

    expect(handler).toHaveBeenCalledTimes(1);
    expect(handler).toHaveBeenCalledWith(destination);
    expect(frameSpy).toHaveBeenCalledWith(destination, "*");
  });

  it("hands the app-message handler neither a contract type, which the embed endpoint's observer takes, nor a frame's message", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    const handler = vi.fn();
    setEmbedderAppMessageHandler(handler);

    post({ type: "minds:focus-chat", chatId: "agent-7" }, "https://chrome.example", chrome);
    post({ type: "minds:show-routine", routine_id: "inbox-digest" }, SHELL_ORIGIN, frameWindow(frame));
    post({ type: "open:file", path: "/home/user/plan.md" }, SHELL_ORIGIN, frameWindow(frame));

    expect(handler).not.toHaveBeenCalled();
  });

  it("forwards nothing upward on a top-level page", () => {
    const frame = mountFrame();
    // window.parent === window here; a post to it would come straight back as a message
    // from the shell's own window, which must not be mistaken for the chrome.
    const selfSpy = vi.spyOn(window, "postMessage");
    post({ type: "minds:open-help" }, SHELL_ORIGIN, frameWindow(frame));
    expect(selfSpy).not.toHaveBeenCalled();
  });
});

describe("the shell side of the app contract", () => {
  it("dispatches a shell: message to its handler with the posting frame, and never up to the chrome", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    const handler = vi.fn();
    setChildFrameMessageHandler("shell:open", handler);

    post({ type: "shell:open", address: "app:chat?instance=agent-2" }, SHELL_ORIGIN, frameWindow(frame));

    expect(handler).toHaveBeenCalledTimes(1);
    expect(handler.mock.calls[0][0]).toBe(frame);
    expect(handler.mock.calls[0][1]).toEqual({ type: "shell:open", address: "app:chat?instance=agent-2" });
    expect(chrome.postMessage).not.toHaveBeenCalled();
  });

  it("ignores a shell: message from a foreign origin or an unknown window", () => {
    const frame = mountFrame();
    const handler = vi.fn();
    setChildFrameMessageHandler("shell:focused", handler);

    post({ type: "shell:focused" }, FOREIGN_ORIGIN, frameWindow(frame));
    post({ type: "shell:focused" }, SHELL_ORIGIN, {});

    expect(handler).not.toHaveBeenCalled();
  });

  it("sends a contract message to one frame", () => {
    const frame = mountFrame();
    const spy = vi.spyOn(frameWindow(frame), "postMessage");
    sendToChildFrame(frame, "shell:handshake", { clientId: "client-1", tabId: "tab-1" });
    expect(spy).toHaveBeenCalledWith({ type: "shell:handshake", clientId: "client-1", tabId: "tab-1" }, "*");
  });
});

describe("the voice messages", () => {
  const CONNECTION_ID = "0123456789abcdef0123456789abcdef";
  const OTHER_ID = "fedcba9876543210fedcba9876543210";
  const CHROME_ORIGIN = "https://chrome.example";
  const REQUEST = { protocol: 1, engine: { id: "moonshine-base", repo: "r/r", commit: "c" } };

  function connect(frame: HTMLIFrameElement, connectionId: string, origin: string = SHELL_ORIGIN): void {
    post({ type: "minds:voice-connect", connectionId, request: REQUEST }, origin, frameWindow(frame));
  }

  it("delivers an answer to the frame that asked and to no other frame, nor to the app-message handler", () => {
    const chrome = framedUnderChrome();
    const asker = mountFrame();
    const bystander = mountFrame();
    const askerSpy = vi.spyOn(frameWindow(asker), "postMessage");
    const bystanderSpy = vi.spyOn(frameWindow(bystander), "postMessage");
    const appHandler = vi.fn();
    setEmbedderAppMessageHandler(appHandler);

    connect(asker, CONNECTION_ID);
    expect(chrome.postMessage).toHaveBeenCalledWith(expect.objectContaining({ connectionId: CONNECTION_ID }), "*");
    const words = {
      type: "minds:voice-message",
      connectionId: CONNECTION_ID,
      message: { type: "result", id: 1, text: "hi", words: null },
    };
    post({ type: "minds:voice-connected", connectionId: CONNECTION_ID, ok: true }, CHROME_ORIGIN, chrome);
    post(words, CHROME_ORIGIN, chrome);

    expect(askerSpy.mock.calls.map((call) => (call[0] as { type: string }).type)).toEqual([
      "minds:voice-connected",
      "minds:voice-message",
    ]);
    expect(bystanderSpy).not.toHaveBeenCalled();
    expect(appHandler).not.toHaveBeenCalled();
  });

  it("drops an answer for an id no frame owns", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    const spy = vi.spyOn(frameWindow(frame), "postMessage");
    post({ type: "minds:voice-closed", connectionId: CONNECTION_ID, reason: "idle" }, CHROME_ORIGIN, chrome);
    expect(spy).not.toHaveBeenCalled();
  });

  it("passes a send or a close up only from the frame that owns the connection", () => {
    const chrome = framedUnderChrome();
    const owner = mountFrame();
    const other = mountFrame();
    connect(owner, CONNECTION_ID);
    chrome.postMessage.mockClear();

    post(
      { type: "minds:voice-send", connectionId: CONNECTION_ID, message: { type: "load" } },
      SHELL_ORIGIN,
      frameWindow(other),
    );
    post({ type: "minds:voice-close", connectionId: CONNECTION_ID }, SHELL_ORIGIN, frameWindow(other));
    expect(chrome.postMessage).not.toHaveBeenCalled();
    post(
      { type: "minds:voice-send", connectionId: CONNECTION_ID, message: { type: "load" } },
      SHELL_ORIGIN,
      frameWindow(owner),
    );
    expect(chrome.postMessage).toHaveBeenCalledTimes(1);
  });

  it("drops a connect under an id another frame owns", () => {
    const chrome = framedUnderChrome();
    const owner = mountFrame();
    const other = mountFrame();
    connect(owner, CONNECTION_ID);
    connect(other, CONNECTION_ID);
    expect(chrome.postMessage).toHaveBeenCalledTimes(1);
  });

  it("takes no voice message from a frame outside the workspace's origin family, though it takes its other minds: messages", () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    frame.src = "http://127.0.0.1:7001/";
    connect(frame, CONNECTION_ID, "http://127.0.0.1:7001");
    post(
      { type: "minds:voice-describe", callId: OTHER_ID, request: REQUEST },
      "http://127.0.0.1:7001",
      frameWindow(frame),
    );
    expect(chrome.postMessage).not.toHaveBeenCalled();
    post({ type: "minds:open-help" }, "http://127.0.0.1:7001", frameWindow(frame));
    expect(chrome.postMessage).toHaveBeenCalledTimes(1);
  });

  it("closes the connections of a frame released for going or loading afresh, and no other frame's", () => {
    const chrome = framedUnderChrome();
    const leaving = mountFrame();
    const staying = mountFrame();
    connect(leaving, CONNECTION_ID);
    connect(staying, OTHER_ID);
    chrome.postMessage.mockClear();

    releaseVoiceOf(leaving);
    releaseVoiceOf(leaving);

    expect(chrome.postMessage.mock.calls).toEqual([[{ type: "minds:voice-close", connectionId: CONNECTION_ID }, "*"]]);
  });

  it(`holds at most ${MAX_VOICE_ROUTES} connections`, () => {
    const chrome = framedUnderChrome();
    const frame = mountFrame();
    for (let index = 0; index <= MAX_VOICE_ROUTES; index += 1) connect(frame, index.toString(16).padStart(32, "0"));
    expect(chrome.postMessage).toHaveBeenCalledTimes(MAX_VOICE_ROUTES);
  });

  it("passes nothing up and notes nothing on a top-level page", () => {
    const frame = mountFrame();
    const selfSpy = vi.spyOn(window, "postMessage");
    connect(frame, CONNECTION_ID);
    releaseVoiceOf(frame);
    expect(selfSpy).not.toHaveBeenCalled();
  });
});
