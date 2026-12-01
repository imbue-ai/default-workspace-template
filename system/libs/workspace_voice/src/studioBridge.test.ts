import { describe, expect, it } from "vitest";
import { readStudioVoiceBridge } from "./studioBridge";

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
