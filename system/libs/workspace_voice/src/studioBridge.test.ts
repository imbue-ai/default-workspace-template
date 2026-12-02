import { describe, expect, it } from "vitest";
import { findStudioVoiceBridge, readStudioVoiceBridge } from "./studioBridge";

const describeService = async () => ({ offered: false, reason: "disabled" });
const connect = async () => ({ ok: false, reason: "disabled" });

describe("readStudioVoiceBridge", () => {
  it("finds the bridge an embedding app put on the page's global", () => {
    const bridge = { version: 1, describe: describeService, connect };
    expect(readStudioVoiceBridge({ imbueStudioVoice: bridge })).toBe(bridge);
  });

  it("finds none on a global that has none, or that is no object at all", () => {
    expect(readStudioVoiceBridge({})).toBeNull();
    expect(readStudioVoiceBridge({ imbueStudioVoice: null })).toBeNull();
    expect(readStudioVoiceBridge(undefined)).toBeNull();
    expect(readStudioVoiceBridge(null)).toBeNull();
    expect(readStudioVoiceBridge("a page")).toBeNull();
  });

  it("takes nothing for a bridge but an object of the version it reads, with both functions", () => {
    const candidates: unknown[] = [
      "bridge",
      () => undefined,
      { version: 2, describe: describeService, connect },
      { version: "1", describe: describeService, connect },
      { describe: describeService, connect },
      { version: 1, connect },
      { version: 1, describe: describeService },
      { version: 1, describe: "describe", connect },
      { version: 1, describe: describeService, connect: {} },
    ];
    for (const candidate of candidates) {
      expect(readStudioVoiceBridge({ imbueStudioVoice: candidate }), JSON.stringify(candidate)).toBeNull();
    }
  });

  it("finds none where reading the global, or the bridge, throws", () => {
    const thrower = (): never => {
      throw new Error("not for this page");
    };
    const guardedGlobal = Object.defineProperty({}, "imbueStudioVoice", { get: thrower });
    expect(readStudioVoiceBridge(guardedGlobal)).toBeNull();
    const guardedBridge = Object.defineProperty({ describe: describeService, connect }, "version", { get: thrower });
    expect(readStudioVoiceBridge({ imbueStudioVoice: guardedBridge })).toBeNull();
  });
});

/** A bridge an app might have put on a window, told apart by ``who``. */
function bridgeOf(who: string) {
  return { version: 1, describe: describeService, connect, who };
}

/** A window as the lookup reads one: the bridge on it, if any, and its parent. The top window is its own parent. */
function frame(bridge: unknown, parent?: object): Record<string, unknown> {
  const made: Record<string, unknown> = {};
  if (bridge !== undefined) made.imbueStudioVoice = bridge;
  made.parent = parent ?? made;
  return made;
}

describe("findStudioVoiceBridge", () => {
  it("finds the bridge on the page's parent when the page's own window has none", () => {
    const root = frame(bridgeOf("the chat root"));
    expect(findStudioVoiceBridge(frame(undefined, root))).toBe(root.imbueStudioVoice);
  });

  it("finds the nearest bridge up the chain of parents, the page's own first, and none where no window has one", () => {
    const top = frame(bridgeOf("the top window"));
    const shell = frame(bridgeOf("the workspace's shell"), top);
    const bare = frame(undefined, shell);
    // Past a parent that has none, to the first window that has one, and no further.
    expect(findStudioVoiceBridge(frame(undefined, bare))).toBe(shell.imbueStudioVoice);
    const own = frame(bridgeOf("the page itself"), shell);
    expect(findStudioVoiceBridge(own)).toBe(own.imbueStudioVoice);
    // A page in a plain browser, however it is framed.
    const plainTop = frame(undefined);
    expect(findStudioVoiceBridge(plainTop)).toBeNull();
    expect(findStudioVoiceBridge(frame(undefined, frame(undefined, plainTop)))).toBeNull();
  });

  /** A window of another origin: a page may read which window is its parent, and nothing else of it. */
  function crossOriginFrame(parent?: object): object {
    const made = {};
    Object.defineProperty(made, "imbueStudioVoice", {
      get: () => {
        throw new Error("Blocked a frame from accessing a cross-origin frame.");
      },
    });
    Object.defineProperty(made, "parent", { value: parent ?? made });
    return made;
  }

  it("takes a window of another origin for one with no bridge, and looks on past it", () => {
    const top = frame(bridgeOf("the top window"));
    expect(findStudioVoiceBridge(frame(undefined, crossOriginFrame(top)))).toBe(top.imbueStudioVoice);
    // The page of a shared workspace in a browser: every window above it is another origin's.
    expect(findStudioVoiceBridge(frame(undefined, crossOriginFrame(crossOriginFrame())))).toBeNull();
  });

  it("passes over what is not a bridge it can read, on the page or on the way up", () => {
    const top = frame(bridgeOf("the top window"));
    const newer = { version: 2, describe: describeService, connect };
    expect(findStudioVoiceBridge(frame(undefined, frame(newer, top)))).toBe(top.imbueStudioVoice);
    expect(findStudioVoiceBridge(frame("not a bridge", top))).toBe(top.imbueStudioVoice);
    expect(findStudioVoiceBridge(frame(newer))).toBeNull();
  });

  it("stops where there is no parent to be read", () => {
    // A realm that is no window at all, and a window whose parent is gone.
    expect(findStudioVoiceBridge({})).toBeNull();
    expect(findStudioVoiceBridge({ parent: null })).toBeNull();
    expect(findStudioVoiceBridge(undefined)).toBeNull();
    const unreadable = Object.defineProperty({}, "parent", {
      get: () => {
        throw new Error("not for this page");
      },
    });
    expect(findStudioVoiceBridge(unreadable)).toBeNull();
  });

  it("gives up on a chain longer than any page is nested in, rather than follow one that might never end", () => {
    let deep: Record<string, unknown> = frame(bridgeOf("a window a hundred up"));
    for (let depth = 0; depth < 100; depth += 1) deep = frame(undefined, deep);
    expect(findStudioVoiceBridge(deep)).toBeNull();
    // Deeper than pages are nested in practice is still well within reach.
    let nested: Record<string, unknown> = frame(bridgeOf("a window ten up"));
    const far = nested.imbueStudioVoice;
    for (let depth = 0; depth < 10; depth += 1) nested = frame(undefined, nested);
    expect(findStudioVoiceBridge(nested)).toBe(far);
  });
});
