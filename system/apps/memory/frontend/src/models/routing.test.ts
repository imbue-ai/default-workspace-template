// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { chatUrlOf, notePathOf, pageOf, pathOf, titleOf } from "./routing";

function setChatLabel(label: string): void {
  const meta = document.createElement("meta");
  meta.name = "memory-chat-label";
  meta.content = label;
  document.head.appendChild(meta);
}

afterEach(() => {
  document.head.querySelectorAll('meta[name="memory-chat-label"]').forEach((meta) => meta.remove());
});

describe("pageOf", () => {
  it("reads the list, a memory and the recent changes off the path", () => {
    expect(pageOf("/")).toEqual({ kind: "list" });
    expect(pageOf("/notes/tea")).toEqual({ kind: "note", noteId: "tea" });
    expect(pageOf("/notes/green%20tea")).toEqual({ kind: "note", noteId: "green tea" });
    expect(pageOf("/changes")).toEqual({ kind: "changes" });
  });

  it("takes a path it does not know for the list", () => {
    expect(pageOf("/notes")).toEqual({ kind: "list" });
    expect(pageOf("/somewhere/else")).toEqual({ kind: "list" });
  });
});

describe("pathOf", () => {
  it("serves each page at its own path, a memory's id escaped", () => {
    expect(pathOf({ kind: "list" })).toBe("/");
    expect(pathOf({ kind: "changes" })).toBe("/changes");
    expect(notePathOf("green tea")).toBe("/notes/green%20tea");
    expect(pathOf({ kind: "note", noteId: "tea" })).toBe("/notes/tea");
  });
});

describe("titleOf", () => {
  it("names a memory's page by its title once known, by its id before", () => {
    expect(titleOf({ kind: "list" }, null)).toBe("Memory");
    expect(titleOf({ kind: "changes" }, null)).toBe("Recent changes");
    expect(titleOf({ kind: "note", noteId: "tea" }, null)).toBe("tea");
    expect(titleOf({ kind: "note", noteId: "tea" }, "Tea")).toBe("Tea");
  });
});

describe("chatUrlOf", () => {
  it("puts the chat app's label on this workspace's coordinate, with the chat selected", () => {
    setChatLabel("chat-x7k9q2w1");
    expect(chatUrlOf("agent-1", "memory-ab12cd34.host-1a2b3c4d.localhost", "http:")).toBe(
      "http://chat-x7k9q2w1.host-1a2b3c4d.localhost/?chat=agent-1",
    );
  });

  it("falls back to the chat app's name while it has no label", () => {
    expect(chatUrlOf("agent 1", "memory-ab12cd34.host-1a2b3c4d.localhost", "http:")).toBe(
      "http://chat.host-1a2b3c4d.localhost/?chat=agent%201",
    );
  });
});
