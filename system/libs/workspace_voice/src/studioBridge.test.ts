import { describe, expect, it } from "vitest";
import { readStudioVoiceBridge } from "./studioBridge";

const describeService = async () => ({ offered: false, reason: "disabled" });
const connect = async () => ({ ok: false, reason: "disabled" });

describe("readStudioVoiceBridge", () => {
  it("finds the bridge an embedding app put on the page's global", () => {
    const bridge = { version: 1, describe: describeService, connect };
    expect(readStudioVoiceBridge({ imbueStudioVoice: bridge })).toBe(bridge);
  });
});
