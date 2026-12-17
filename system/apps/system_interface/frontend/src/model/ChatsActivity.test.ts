/**
 * What the chats ask of the user, for the phone bar's chat control: a chat waiting on the user outranks one that
 * stopped on an error, and nothing else is marked.
 */
import { afterEach, describe, expect, it } from "vitest";
import { applyChatsActivity, chatAlert, resetChatsActivityForTesting } from "./ChatsActivity";
import type { ChatActivityStatus } from "./records";

afterEach(resetChatsActivityForTesting);

function report(...statuses: ChatActivityStatus[]): void {
  applyChatsActivity(
    statuses.map((status, index) => ({ chat_id: `agent-${index}`, title: `Chat ${index}`, status, kind: "agent" })),
  );
}

describe("chatAlert", () => {
  it("is none before any report and when no chat waits on the user or failed", () => {
    expect(chatAlert()).toBeNull();
    report("working", "background", "idle", "stopped");
    expect(chatAlert()).toBeNull();
  });

  it("marks a chat waiting on the user, and one that stopped on an error", () => {
    report("idle", "attention");
    expect(chatAlert()).toBe("needs-you");
    report("working", "error");
    expect(chatAlert()).toBe("error");
  });

  it("puts a chat waiting on the user ahead of one that failed, whichever is listed first", () => {
    report("error", "attention");
    expect(chatAlert()).toBe("needs-you");
    report("attention", "error");
    expect(chatAlert()).toBe("needs-you");
  });

  it("follows the latest report, which drops a chat that was answered", () => {
    report("attention");
    report("idle");
    expect(chatAlert()).toBeNull();
  });
});
