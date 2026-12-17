import { describe, expect, it, vi } from "vitest";

const { mockRequest, unseenListeners } = vi.hoisted(() => ({
  mockRequest: vi.fn(),
  unseenListeners: [] as (() => void)[],
}));
vi.mock("mithril", () => ({ default: { request: mockRequest, redraw: vi.fn() } }));
vi.mock("@imbue/workspace-ui/src/base-path", () => ({ apiUrl: (path: string) => path }));
vi.mock("./Chats", () => ({ addUnseenUpdatedListener: (listener: () => void) => unseenListeners.push(listener) }));

async function loadUnseen(): Promise<typeof import("./Unseen")> {
  vi.resetModules();
  mockRequest.mockReset();
  unseenListeners.length = 0;
  return import("./Unseen");
}

/** A request answer the test settles when it chooses. */
function heldAnswer(): { promise: Promise<unknown>; settle: (answer: unknown) => void } {
  let settle: (answer: unknown) => void = () => undefined;
  const promise = new Promise<unknown>((resolve) => {
    settle = resolve;
  });
  return { promise, settle };
}

describe("watchUnseenChats", () => {
  it("reads the viewer's unseen chats, and again on every unseen_updated push", async () => {
    const unseen = await loadUnseen();
    mockRequest.mockResolvedValueOnce({ chat_ids: ["agent-1", "agent-2"] });

    await unseen.watchUnseenChats();
    expect([...unseen.getUnseenChatIds()]).toEqual(["agent-1", "agent-2"]);

    mockRequest.mockResolvedValueOnce({ chat_ids: ["agent-2"] });
    unseenListeners.forEach((listener) => listener());
    await vi.waitFor(() => expect([...unseen.getUnseenChatIds()]).toEqual(["agent-2"]));
    expect(mockRequest).toHaveBeenCalledWith({ method: "GET", url: "/api/chats/unseen" });
  });

  it("reads once more after a push that came while a read was out, whose answer may predate the change", async () => {
    const unseen = await loadUnseen();
    const first = heldAnswer();
    mockRequest.mockReturnValueOnce(first.promise);
    const watched = unseen.watchUnseenChats();

    mockRequest.mockResolvedValueOnce({ chat_ids: [] });
    unseenListeners.forEach((listener) => listener());
    first.settle({ chat_ids: ["agent-1"] });
    await watched;

    await vi.waitFor(() => expect(mockRequest).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect([...unseen.getUnseenChatIds()]).toEqual([]));
  });
});

describe("noteChatPicked", () => {
  it("takes the picked chat's mark off at once and tells the chat app the viewer saw it", async () => {
    const unseen = await loadUnseen();
    mockRequest.mockResolvedValueOnce({ chat_ids: ["agent-1", "agent-2"] });
    await unseen.watchUnseenChats();
    mockRequest.mockResolvedValueOnce({ ok: true });

    unseen.noteChatPicked("agent-1");

    expect([...unseen.getUnseenChatIds()]).toEqual(["agent-2"]);
    expect(mockRequest).toHaveBeenLastCalledWith({ method: "POST", url: "/api/chats/agent-1/seen" });
  });
});
