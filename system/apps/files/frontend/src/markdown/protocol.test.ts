import { describe, expect, it } from "vitest";

import { readFrameMessage } from "./protocol";

describe("what the markdown frame may say to the page", () => {
  it("takes the frame's word that it is listening, and that the document is drawn or could not be", () => {
    for (const type of ["ready", "shown", "failed"]) {
      expect(readFrameMessage({ type, extra: "ignored" })).toEqual({ type });
    }
    expect(readFrameMessage({ type: "booted" })).toBeNull();
  });

  it("takes a link's address as the file wrote it, and whether a new window was asked for", () => {
    expect(readFrameMessage({ type: "link", href: "other.md#setup", isNewWindow: true })).toEqual({
      type: "link",
      href: "other.md#setup",
      isNewWindow: true,
    });
    expect(readFrameMessage({ type: "link", href: 3, isNewWindow: false })).toBeNull();
    expect(readFrameMessage({ type: "link", href: "other.md", isNewWindow: "yes" })).toBeNull();
    expect(readFrameMessage({ type: "link", href: "x".repeat(8193), isNewWindow: false })).toBeNull();
  });

  it("takes a request for a picture's bytes, by a whole-number id and the address the file wrote", () => {
    expect(readFrameMessage({ type: "picture", id: 3, source: "charts/q4.png" })).toEqual({
      type: "picture",
      id: 3,
      source: "charts/q4.png",
    });
    expect(readFrameMessage({ type: "picture", id: 1.5, source: "a.png" })).toBeNull();
    expect(readFrameMessage({ type: "picture", id: -1, source: "a.png" })).toBeNull();
    expect(readFrameMessage({ type: "picture", id: 1, source: null })).toBeNull();
    expect(readFrameMessage({ type: "picture", id: 1, source: "x".repeat(8193) })).toBeNull();
  });

  it("takes nothing else", () => {
    expect(readFrameMessage(null)).toBeNull();
    expect(readFrameMessage("ready")).toBeNull();
    expect(readFrameMessage({ type: "open-file", path: "/etc/passwd" })).toBeNull();
  });
});
