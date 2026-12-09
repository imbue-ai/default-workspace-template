// @vitest-environment jsdom
/**
 * The rail's status marks: a chat waiting on a background task wears the dashed ring, a working one the breathing
 * dot (pending tasks or not, since the backend reports it working), and an idle one the hollow ring. And the
 * main chat: it leads in its own group, set off from the rest, and its row is marked. And the delete: a confirmed
 * chat leaves the list before the chat app answers, and comes back with the reason on a refusal.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

const verbs = vi.hoisted(() => ({
  stopChat: vi.fn(async (_chatId: string) => undefined),
  startChat: vi.fn(async (_chatId: string) => undefined),
  restartChat: vi.fn(async (_chatId: string) => undefined),
  renameChat: vi.fn(async (_chatId: string, _title: string) => undefined),
  makeMainChat: vi.fn(async (_chatId: string) => undefined),
  destroyChat: vi.fn(async (_chatId: string) => undefined),
}));
vi.mock("./verbs", () => verbs);

import m from "mithril";
import { setParticipantsForTesting } from "../models/Participants";
import { ChatRail, rowMenuRows } from "./ChatRail";
import type { RowMenuContext } from "./ChatRail";
import { chatRailAttrsFixture } from "./chatRailAttrsFixture";
import { chatRowFixture } from "./chatRowFixture";
import { hasPendingDelete, settlePendingDeletes, withoutPendingDeletes } from "./pendingDeletes";
import type { ChatRow } from "./rows";

let root: HTMLElement | null = null;

afterEach(() => {
  settlePendingDeletes(new Set());
  vi.restoreAllMocks();
  if (root === null) return;
  m.mount(root, null);
  root.remove();
  root = null;
});

function mount(rows: readonly ChatRow[]): HTMLElement {
  const mounted = document.createElement("div");
  document.body.appendChild(mounted);
  root = mounted;
  m.mount(mounted, { view: () => m(ChatRail, chatRailAttrsFixture({ rows })) });
  return mounted;
}

function dotClassOf(chatId: string): string {
  const dot = root?.querySelector(`[data-chat-id="${chatId}"] .chat-rail-dot`);
  if (dot === null || dot === undefined) throw new Error(`no status mark for ${chatId}`);
  return dot.getAttribute("class") ?? "";
}

function chatIdsIn(element: Element): string[] {
  return [...element.querySelectorAll<HTMLElement>(".chat-rail-row")].map((rowElement) => rowElement.dataset.chatId!);
}

describe("ChatRail status marks", () => {
  it("draws background as the dashed ring, apart from working and idle", () => {
    const rail = mount([
      chatRowFixture("agent-wait", { status: "background" }),
      chatRowFixture("agent-turn", { status: "working" }),
      chatRowFixture("agent-idle"),
    ]);

    expect(dotClassOf("agent-wait")).toContain("chat-rail-dot--dashed");
    expect(dotClassOf("agent-wait")).not.toContain("chat-rail-dot--pulse");
    expect(dotClassOf("agent-turn")).toContain("chat-rail-dot--pulse");
    expect(dotClassOf("agent-turn")).not.toContain("chat-rail-dot--dashed");
    expect(dotClassOf("agent-idle")).not.toMatch(/chat-rail-dot--(dashed|pulse)/);
    expect(rail.querySelector('[data-chat-id="agent-wait"]')?.getAttribute("data-status")).toBe("background");
  });

  it("leaves idle and stopped chats an empty slot, and dims only the stopped row", () => {
    const rail = mount([chatRowFixture("agent-idle"), chatRowFixture("agent-stopped", { status: "stopped" })]);

    for (const chatId of ["agent-idle", "agent-stopped"]) {
      const dot = rail.querySelector(`[data-chat-id="${chatId}"] .chat-rail-dot`)!;
      expect(dot.tagName).toBe("SPAN");
      expect(dot.childElementCount).toBe(0);
      expect(dotClassOf(chatId)).not.toMatch(/\b(bg-|border)/);
    }
    expect(rail.querySelector('[data-chat-id="agent-stopped"]')?.className).toContain("opacity-50");
    expect(rail.querySelector('[data-chat-id="agent-idle"]')?.className).not.toContain("opacity-50");
  });

  it("draws an interrupted chat with the error's red dot, and never dims it", () => {
    const rail = mount([chatRowFixture("agent-cut-off", { status: "interrupted" })]);

    const row = rail.querySelector('[data-chat-id="agent-cut-off"]')!;
    expect(row.getAttribute("data-status")).toBe("interrupted");
    expect(dotClassOf("agent-cut-off")).toContain("bg-danger");
    expect(row.className).not.toContain("opacity-50");
  });
});

describe("ChatRail participant photos", () => {
  afterEach(() => {
    setParticipantsForTesting(null, []);
  });

  it("shows who has written in a chat only when two or more have, stepping aside under the pointer", () => {
    const rail = mount([
      chatRowFixture("agent-shared", { participants: ["user:josh-1", "user:bob-2"] }),
      chatRowFixture("agent-solo", { participants: ["user:josh-1"] }),
      chatRowFixture("agent-quiet"),
    ]);
    const photos = rail.querySelector('[data-chat-row-people="agent-shared"]');
    expect(photos).not.toBeNull();
    expect(photos?.querySelectorAll("[data-participant-picture]")).toHaveLength(2);
    // Out of the way on hover, where the pencil and the kebab come out.
    expect(photos?.className).toContain("group-hover:hidden");
    expect(rail.querySelector('[data-chat-row-people="agent-solo"]')).toBeNull();
    expect(rail.querySelector('[data-chat-row-people="agent-quiet"]')).toBeNull();
  });

  it("folds the owner's two keys into one owner before counting and drawing", () => {
    setParticipantsForTesting(null, [
      {
        key: "user:josh-1",
        kind: "person",
        display_name: "Josh",
        profile_picture_url: "https://p.example/josh.png",
        email: null,
        handle: "Josh",
        color: "#000",
        is_owner: true,
        is_connected: true,
        last_seen: null,
        last_input_at: null,
      },
    ]);
    const rail = mount([
      chatRowFixture("agent-solo-owner", { participants: ["owner", "user:josh-1"] }),
      chatRowFixture("agent-with-visitor", { participants: ["owner", "user:bob-2"] }),
    ]);
    // The owner annotated before the workspace was shared and after is one person, never a stack of two.
    expect(rail.querySelector('[data-chat-row-people="agent-solo-owner"]')).toBeNull();
    // Folded, the pre-share key draws the owner's picture.
    const photos = rail.querySelector('[data-chat-row-people="agent-with-visitor"]');
    expect(photos?.querySelectorAll("[data-participant-picture]")).toHaveLength(2);
    expect(photos?.querySelector("img")?.getAttribute("src")).toBe("https://p.example/josh.png");
  });
});

describe("ChatRail last-message age", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("writes how long ago each chat was last active at the row's end, and nothing for one never active", () => {
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse("2026-10-27T12:00:00Z"));
    const rail = mount([
      chatRowFixture("agent-recent", { lastActiveMs: Date.parse("2026-10-26T13:00:00Z") }),
      chatRowFixture("agent-old", { lastActiveMs: Date.parse("2026-10-24T12:00:00Z") }),
      chatRowFixture("agent-never"),
    ]);

    const ageOf = (chatId: string) => rail.querySelector(`[data-chat-id="${chatId}"] .chat-rail-age`);
    expect(ageOf("agent-recent")?.textContent).toBe("23h");
    expect(ageOf("agent-old")?.textContent).toBe("3d");
    expect(ageOf("agent-never")).toBeNull();
    expect(ageOf("agent-old")?.className).toContain("group-hover:hidden");
    const titleThenAge = [...(rail.querySelector('[data-chat-id="agent-old"]')?.children ?? [])].map(
      (child) => child.className.split(" ")[0],
    );
    expect(titleThenAge.indexOf("chat-rail-age")).toBe(titleThenAge.indexOf("chat-rail-title") + 1);
  });
});

describe("ChatRail main chat", () => {
  it("sets the main chat alone above the rest, its helpers right under the rule, and marks its row", () => {
    const helper = chatRowFixture("agent-helper", { labels: { agent_created: "true", lead_agent: "agent-welcome" } });
    const rail = mount([chatRowFixture("agent-welcome", { isMain: true }), helper, chatRowFixture("agent-other")]);

    const group = rail.querySelector(".chat-rail-main-group");
    expect(group).not.toBeNull();
    expect(chatIdsIn(group!)).toEqual(["agent-welcome"]);
    expect(chatIdsIn(rail)).toEqual(["agent-welcome", "agent-helper", "agent-other"]);
    expect(rail.querySelector('[data-chat-id="agent-welcome"]')?.getAttribute("data-main")).toBe("true");
    expect(rail.querySelector('[data-chat-id="agent-other"]')?.hasAttribute("data-main")).toBe(false);
  });

  it("draws no main group when no chat is the main chat", () => {
    const rail = mount([chatRowFixture("agent-a"), chatRowFixture("agent-b")]);

    expect(rail.querySelector(".chat-rail-main-group")).toBeNull();
    expect(chatIdsIn(rail)).toEqual(["agent-a", "agent-b"]);
  });

  it("offers to make a chat the main chat, except the main chat itself and a helper another agent started", () => {
    const welcome = chatRowFixture("agent-welcome", { isMain: true });
    const other = chatRowFixture("agent-other");
    const helper = chatRowFixture("agent-helper", { labels: { agent_created: "true", lead_agent: "agent-welcome" } });
    const context = chatRailAttrsFixture({ rows: [welcome, helper, other] });
    const labelsOf = (row: ChatRow): string[] =>
      rowMenuRows(context, row).flatMap((menuRow) => (menuRow.kind === "action" ? [menuRow.label] : []));

    expect(labelsOf(welcome)).not.toContain("Make main chat");
    expect(labelsOf(helper)).not.toContain("Make main chat");
    const makeMain = rowMenuRows(context, other).find(
      (menuRow) => menuRow.kind === "action" && menuRow.key === "make-main",
    );
    if (makeMain?.kind !== "action") throw new Error("no Make main chat row");
    makeMain.onSelect();

    expect(verbs.makeMainChat).toHaveBeenCalledWith("agent-other");
  });

  it("offers a restart on every running chat, the main chat included, and asks first when it is working", () => {
    const main = chatRowFixture("agent-main", { isMain: true });
    const working = chatRowFixture("agent-working", { status: "working", title: "Busy" });
    const stopped = chatRowFixture("agent-stopped", { status: "stopped" });
    const context = chatRailAttrsFixture({ rows: [main, working, stopped] });
    const keysOf = (row: ChatRow): string[] =>
      rowMenuRows(context, row).flatMap((menuRow) =>
        menuRow.kind === "action" && menuRow.key !== undefined ? [menuRow.key] : [],
      );
    const restartOf = (row: ChatRow): (() => void) => {
      const restart = rowMenuRows(context, row).find(
        (menuRow) => menuRow.kind === "action" && menuRow.key === "restart",
      );
      if (restart?.kind !== "action") throw new Error("no Restart chat row");
      expect(restart.label).toBe("Restart chat");
      return restart.onSelect;
    };

    // The main chat has the restart and still no stop; a running chat has both; a stopped one has its own.
    expect(keysOf(main)).toEqual(["rename", "restart", "delete"]);
    expect(keysOf(working)).toEqual(["rename", "make-main", "restart", "stop", "delete"]);
    expect(keysOf(stopped)).toEqual(["rename", "make-main", "start", "delete"]);

    restartOf(main)();
    expect(verbs.restartChat).toHaveBeenCalledWith("agent-main");

    // A chat in the middle of something is restarted only once the user says so.
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    restartOf(working)();
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(String(confirmSpy.mock.calls[0]?.[0])).toContain('"Busy" is in the middle of something');
    expect(verbs.restartChat).not.toHaveBeenCalledWith("agent-working");
    confirmSpy.mockReturnValue(true);
    restartOf(working)();
    expect(verbs.restartChat).toHaveBeenCalledWith("agent-working");
    confirmSpy.mockRestore();
  });

  it("offers no stop on the main chat, which is kept running", () => {
    const main = chatRowFixture("agent-main", { isMain: true });
    const stoppedMain = chatRowFixture("agent-main", { isMain: true, status: "stopped" });
    const other = chatRowFixture("agent-other");
    const context = chatRailAttrsFixture({ rows: [main, other] });
    const keysOf = (row: ChatRow): string[] =>
      rowMenuRows(context, row).flatMap((menuRow) =>
        menuRow.kind === "action" && menuRow.key !== undefined ? [menuRow.key] : [],
      );

    expect(keysOf(main)).not.toContain("stop");
    expect(keysOf(stoppedMain)).not.toContain("start");
    expect(keysOf(other)).toContain("stop");
  });

  it("offers a restart, not a stop, on a chat whose agent stopped mid-turn, and a stop once it runs again", () => {
    const interrupted = chatRowFixture("agent-cut-off", { status: "interrupted", isAgentProcessDead: true });
    const restarted = chatRowFixture("agent-restarted", { status: "interrupted", isAgentProcessDead: false });
    const context = chatRailAttrsFixture({ rows: [interrupted, restarted] });
    const keysOf = (row: ChatRow): string[] =>
      rowMenuRows(context, row).flatMap((menuRow) =>
        menuRow.kind === "action" && menuRow.key !== undefined ? [menuRow.key] : [],
      );

    expect(keysOf(interrupted)).toContain("start");
    expect(keysOf(interrupted)).not.toContain("stop");
    expect(keysOf(restarted)).toContain("stop");
    expect(keysOf(restarted)).not.toContain("start");
  });

  it("gives a chat waiting for its first send its verbs, and a chat being created its rename and delete too", () => {
    const waiting = chatRowFixture("agent-waiting", { kind: "provisional", status: "idle" });
    const creating = chatRowFixture("agent-creating", { kind: "provisional", status: "working" });
    const context = chatRailAttrsFixture({ rows: [waiting, creating] });
    const rail = mount([waiting, creating]);

    expect(
      rowMenuRows(context, waiting).flatMap((menuRow) =>
        menuRow.kind === "action" && menuRow.key !== undefined ? [menuRow.key] : [],
      ),
    ).toEqual(["rename", "make-main", "delete"]);
    expect(
      rowMenuRows(context, creating).flatMap((menuRow) =>
        menuRow.kind === "action" && menuRow.key !== undefined ? [menuRow.key] : [],
      ),
    ).toEqual(["rename", "make-main", "delete"]);
    expect(rail.querySelector('[data-chat-id="agent-waiting"] .chat-rail-rename')).not.toBeNull();
    expect(rail.querySelector('[data-chat-id="agent-creating"] .chat-rail-rename')).not.toBeNull();
  });
});

describe("ChatRail rename during an input-method composition", () => {
  it("keeps the field open until an Enter outside the composition commits the typed name", () => {
    verbs.renameChat.mockClear();
    const row = chatRowFixture("agent-1", { title: "Plan" });
    const rail = mount([row]);
    const rename = rowMenuRows(chatRailAttrsFixture({ rows: [row] }), row).find(
      (menuRow) => menuRow.kind === "action" && menuRow.key === "rename",
    );
    if (rename?.kind !== "action") throw new Error("no Rename row");
    rename.onSelect();
    m.redraw.sync();
    const input = rail.querySelector<HTMLInputElement>(".chat-rail-rename-input")!;

    input.value = "lv'x'ing";
    input.dispatchEvent(new InputEvent("input", { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true }));
    expect(verbs.renameChat).not.toHaveBeenCalled();
    expect(rail.querySelector(".chat-rail-rename-input")).not.toBeNull();

    input.value = "lvxing";
    input.dispatchEvent(new InputEvent("input", { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(verbs.renameChat).toHaveBeenCalledTimes(1);
    expect(verbs.renameChat).toHaveBeenCalledWith("agent-1", "lvxing");
  });
});

describe("ChatRail delete", () => {
  const first = chatRowFixture("agent-first");
  const second = chatRowFixture("agent-second");

  function deleteFromMenu(context: RowMenuContext, row: ChatRow): void {
    const deleteRow = rowMenuRows(context, row).find(
      (menuRow) => menuRow.kind === "action" && menuRow.key === "delete",
    );
    if (deleteRow?.kind !== "action") throw new Error("no Delete chat row");
    deleteRow.onSelect();
  }

  it("takes a confirmed chat off the list before the chat app answers, and moves off it when it is on screen", () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    verbs.destroyChat.mockReturnValueOnce(new Promise<undefined>(() => undefined));
    const onPick = vi.fn<(chatId: string | null) => void>();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second], selectedChatId: first.chatId, onPick }), first);

    expect(withoutPendingDeletes([first, second])).toEqual([second]);
    expect(onPick).toHaveBeenCalledWith(second.chatId);
    expect(verbs.destroyChat).toHaveBeenCalledWith(first.chatId);
  });

  it("stays on the chat on screen when another one is deleted", () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    verbs.destroyChat.mockReturnValueOnce(new Promise<undefined>(() => undefined));
    const onPick = vi.fn<(chatId: string | null) => void>();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second], selectedChatId: first.chatId, onPick }), second);

    expect(withoutPendingDeletes([first, second])).toEqual([first]);
    expect(onPick).not.toHaveBeenCalled();
  });

  it("does nothing when the question is declined", () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    verbs.destroyChat.mockClear();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first], selectedChatId: first.chatId }), first);

    expect(hasPendingDelete()).toBe(false);
    expect(verbs.destroyChat).not.toHaveBeenCalled();
  });

  it("brings the chat back and says why when the chat app refuses", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const alertSpy = vi.spyOn(window, "alert").mockImplementation(() => undefined);
    verbs.destroyChat.mockRejectedValueOnce(new Error("mngr failed"));
    const onDeleteRefused = vi.fn<() => void>();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second], onDeleteRefused }), first);
    expect(hasPendingDelete()).toBe(true);

    await vi.waitFor(() => expect(alertSpy).toHaveBeenCalledTimes(1));
    expect(withoutPendingDeletes([first, second])).toEqual([first, second]);
    expect(onDeleteRefused).toHaveBeenCalledTimes(1);
    expect(alertSpy.mock.calls[0][0]).toContain("mngr failed");
  });
});

describe("ChatRail rooms", () => {
  it("draws a room with the people glyph and its mention mark, and offers it rename, stop or restart, and delete", () => {
    const lounge = chatRowFixture("room-0123456789abcdef", { kind: "room", title: "Lounge", hasMention: true });
    const busy = chatRowFixture("room-fedcba9876543210", { kind: "room", title: "Hall", status: "working" });
    const stopped = chatRowFixture("room-0000000000000001", { kind: "room", title: "Attic", status: "stopped" });
    const rail = mount([lounge, busy]);

    expect(rail.querySelector('[data-chat-id="room-0123456789abcdef"] .chat-rail-room-glyph')).not.toBeNull();
    expect(rail.querySelector('[data-chat-id="room-0123456789abcdef"] .chat-rail-dot')).toBeNull();
    expect(rail.querySelector('[data-chat-id="room-0123456789abcdef"] [data-chat-row-mention]')).not.toBeNull();
    // While an agent the room asked works, the room wears the working dot, as any chat does.
    expect(dotClassOf("room-fedcba9876543210")).toContain("chat-rail-dot--pulse");
    expect(rail.querySelector('[data-chat-id="room-fedcba9876543210"] [data-chat-row-mention]')).toBeNull();
    const context = chatRailAttrsFixture({ rows: [lounge, busy, stopped] });
    const labelsOf = (row: ChatRow): string[] =>
      rowMenuRows(context, row).map((menuRow) => (menuRow.kind === "action" ? menuRow.label : "-"));
    // A room's reader is stopped and restarted from the menu like any chat's agent, and never made the main chat.
    expect(labelsOf(lounge)).toEqual(["Rename", "Stop room", "-", "Delete room"]);
    expect(labelsOf(stopped)).toEqual(["Rename", "Restart room", "-", "Delete room"]);
  });
});
