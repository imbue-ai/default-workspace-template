// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
});

const openChatPage = vi.hoisted(() => vi.fn());
vi.mock("../shell", () => ({ openChatPage, openSubagentView: vi.fn() }));

import m from "mithril";

import { SubagentView } from "./SubagentView";
import { framePageInShell } from "../shellConnectionFixture";
import { FakeEventSource, setPageVisible } from "../models/eventSourceFixture";
import type { TranscriptEvent } from "../models/Response";

const ATTRS = { chatId: "agent-1", agentId: "agent-1", subagentSessionId: "session-1" };

/** What mithril rejects with for a non-2xx answer. */
function rejection(code: number, response: unknown, message = "null"): Error {
  return Object.assign(new Error(message), { code, response });
}

function userTurn(id: string): TranscriptEvent {
  return {
    timestamp: "2026-01-01T00:00:00Z",
    type: "user_message",
    event_id: id,
    source: "test",
    message_uuid: id,
    role: "user",
    content: `words of ${id}`,
  };
}

/** Let what is pending land, and draw it. */
async function settled(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 5));
  m.redraw.sync();
}

async function mounted(): Promise<HTMLElement> {
  const root = document.createElement("div");
  document.body.appendChild(root);
  m.mount(root, { view: () => m(SubagentView, ATTRS) });
  await new Promise((resolve) => setTimeout(resolve, 5));
  m.redraw.sync();
  return root;
}

describe("the side conversation view", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    openChatPage.mockClear();
    vi.restoreAllMocks();
    // jsdom has none; the transcript's scroll engine watches the list with one.
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe(): void {}
        unobserve(): void {}
        disconnect(): void {}
      },
    );
  });

  it("says a stale side conversation is gone and leads back to the chat", async () => {
    vi.spyOn(m, "request").mockRejectedValue(
      rejection(404, {
        detail: "Chat 'agent-1' has no agent 'agent-9'",
        user_facing_message: "This side conversation is no longer available.",
        kind: "side_conversation_gone",
        routine: true,
      }),
    );
    const root = await mounted();

    expect(root.textContent).toContain("This side conversation is no longer available.");
    expect(root.textContent).not.toContain("agent-9");
    const back = Array.from(root.querySelectorAll("button")).find((b) => b.textContent === "Back to the chat");
    back!.click();
    expect(openChatPage).toHaveBeenCalledWith("agent-1");
  });

  it("says a load that failed couldn't be done, keeps the server text behind See details, and loads again", async () => {
    const shell = framePageInShell(true);
    const request = vi
      .spyOn(m, "request")
      .mockRejectedValue(rejection(500, { detail: "Could not read the session file" }));
    const root = await mounted();

    expect(root.querySelector(".failure-state-message")?.textContent).toBe("This conversation couldn't be loaded.");
    expect(root.querySelector(".see-details-text")?.textContent).toContain("Could not read the session file");
    const buttons = Array.from(root.querySelectorAll(".message-list-error button")).map((b) => b.textContent);
    expect(buttons).toEqual(["Try again", "Ask an agent to fix this"]);
    (root.querySelector(".ask-agent-to-fix") as HTMLElement).click();
    expect(String(shell.posted("shell:ask-agent")[0]?.text)).toContain("Could not read the session file");
    shell.release();

    (root.querySelector(".failure-state-action") as HTMLElement).click();
    await new Promise((resolve) => setTimeout(resolve, 5));
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("reconnects when the page is back in sight, and shows what it missed under what it already showed", async () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    FakeEventSource.instances = [];
    const request = vi.spyOn(m, "request").mockResolvedValue({ events: [userTurn("turn-1")], metadata: null });
    const root = await mounted();
    FakeEventSource.latest().onopen?.();
    setPageVisible(false);
    FakeEventSource.latest().onerror?.();

    request.mockResolvedValue({ events: [userTurn("turn-1"), userTurn("turn-2")], metadata: null });
    setPageVisible(true);
    expect(FakeEventSource.instances).toHaveLength(2);
    FakeEventSource.latest().onopen?.();
    FakeEventSource.latest().onmessage?.({ data: JSON.stringify(userTurn("turn-3")) });
    m.redraw.sync();
    expect(root.textContent).toContain("words of turn-1");
    await settled();

    expect(root.textContent).toMatch(/words of turn-1.*words of turn-2.*words of turn-3/s);
    m.mount(root, null);
  });

  it("opens no stream for a view that was closed before its conversation loaded", async () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    FakeEventSource.instances = [];
    vi.spyOn(m, "request").mockResolvedValue({ events: [], metadata: null });
    const root = document.createElement("div");
    document.body.appendChild(root);
    m.mount(root, { view: () => m(SubagentView, ATTRS) });
    m.mount(root, null);
    await settled();

    expect(FakeEventSource.instances).toEqual([]);
  });
});
