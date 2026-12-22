// @vitest-environment jsdom
/**
 * The rail's status marks: a chat waiting on a background task wears the dashed ring, a working one the breathing
 * dot (pending tasks or not, since the backend reports it working), and an idle one the hollow ring. And the
 * main chat: it leads in its own group, set off from the rest, and its row is marked. And the delete: a confirmed
 * chat leaves the list before the chat app answers, and comes back with the reason in a toast on a refusal. And a
 * refused rename: a name another chat has keeps the field open with a line saying so, and any other refusal says why
 * in a toast naming the chat.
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
vi.mock("./verbs", async (importActual) => ({ ...(await importActual<typeof import("./verbs")>()), ...verbs }));

import m from "mithril";
import { installElementContextMenu } from "@imbue/workspace-ui/src/context_menu";
import { HttpError } from "@imbue/workspace-ui/src/models/http";
import { readFailure } from "@imbue/workspace-ui/src/models/failure";
import { setParticipantsForTesting } from "../models/Participants";
import { ChatRail, endRenameOfUnlisted, railContextMenuRoutes, rowMenuRows } from "./ChatRail";
import type { ChatRailAttrs, RowMenuContext } from "./ChatRail";
import { chatRailAttrsFixture } from "./chatRailAttrsFixture";
import { chatRowFixture } from "./chatRowFixture";
import { hasPendingDelete, settlePendingDeletes, withoutPendingDeletes } from "./pendingDeletes";
import { RootConfirmView } from "./rootConfirm";
import { ChatToasts, chatToasts } from "../chatToasts";
import { NameTakenError } from "./verbs";
import type { ChatRow } from "./rows";

/** The error a chat route throws when it refuses with ``detail``. */
function refusal(Kind: typeof HttpError, status: number, detail: string): HttpError {
  return new Kind(readFailure({ status, body: { detail }, rawText: null, requestKind: "change" }));
}

let root: HTMLElement | null = null;

afterEach(() => {
  settlePendingDeletes(new Set());
  vi.restoreAllMocks();
  endRenameOfUnlisted(new Set());
  for (const toast of chatToasts.current()) chatToasts.dismiss(toast.id);
  if (root === null) return;
  m.mount(root, null);
  root.remove();
  root = null;
});

/** A shell connection that can ask an agent and open a bug report, recording each. */
const shell = {
  hasShell: () => true,
  askAgent: vi.fn(async (_text: string) => ({ isOpened: true as const })),
  canReportBug: () => true,
  reportBug: vi.fn(),
};

/** Mount the list over ``rows``, or over what ``rows`` answers at each draw for a test whose list changes, with the
 *  root's toasts beside it. */
function mount(
  rows: readonly ChatRow[] | (() => readonly ChatRow[]),
  overrides: Partial<ChatRailAttrs> = {},
): HTMLElement {
  const rowsNow = typeof rows === "function" ? rows : () => rows;
  const mounted = document.createElement("div");
  document.body.appendChild(mounted);
  root = mounted;
  m.mount(mounted, {
    view: () => [
      m(ChatRail, chatRailAttrsFixture({ ...overrides, rows: rowsNow() })),
      m(RootConfirmView),
      m(ChatToasts, { connection: shell }),
    ],
  });
  return mounted;
}

/** The newest toast, drawn. */
function latestToast(): HTMLElement | null {
  m.redraw.sync();
  const toasts = document.querySelectorAll<HTMLElement>("[data-toast]");
  return toasts.length === 0 ? null : toasts[toasts.length - 1]!;
}

function noticeText(): string | null {
  return latestToast()?.textContent ?? null;
}

function isToastUp(): boolean {
  return chatToasts.current().length > 0;
}

function noticeButton(label: string): HTMLButtonElement {
  const button = [...(latestToast()?.querySelectorAll<HTMLButtonElement>("button") ?? [])].find(
    (candidate) => candidate.textContent === label,
  );
  if (button === undefined) throw new Error(`no "${label}" button on the toast`);
  return button;
}

/** Answer the question that is up, mounting a bare view to draw it when nothing does. */
function answerConfirm(answer: "confirm" | "cancel"): void {
  const selector = answer === "confirm" ? ".destroy-dialog-btn-destroy" : ".destroy-dialog-btn-cancel";
  if (root === null) {
    const mounted = document.createElement("div");
    document.body.appendChild(mounted);
    m.mount(mounted, RootConfirmView);
    document.querySelector<HTMLButtonElement>(selector)!.click();
    m.mount(mounted, null);
    mounted.remove();
    return;
  }
  m.redraw.sync();
  document.querySelector<HTMLButtonElement>(selector)!.click();
  m.redraw.sync();
}

/** Choose Delete from ``row``'s menu, and answer its question with ``answer``. */
function deleteFromMenu(context: RowMenuContext, row: ChatRow, answer: "delete" | "cancel" = "delete"): void {
  const deleteRow = rowMenuRows(context, row).find((menuRow) => menuRow.kind === "action" && menuRow.key === "delete");
  if (deleteRow?.kind !== "action") throw new Error("no Delete chat row");
  deleteRow.onSelect();
  answerConfirm(answer === "delete" ? "confirm" : "cancel");
}

/** Hold the next ``count`` renames unanswered; the refusers returned refuse them, in order. */
function holdRenames(count: number): ((error: unknown) => void)[] {
  const refusals: ((error: unknown) => void)[] = [];
  for (let index = 0; index < count; index += 1) {
    verbs.renameChat.mockReturnValueOnce(
      new Promise<undefined>((_resolve, reject) => {
        refusals.push(reject);
      }),
    );
  }
  return refusals;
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
    expect(rail.querySelector('[data-chat-id="agent-stopped"]')?.className).toContain("opacity-dimmed");
    expect(rail.querySelector('[data-chat-id="agent-idle"]')?.className).not.toContain("opacity-dimmed");
  });

  it("draws the chat on screen in the selected fill, and only that one", () => {
    const mounted = document.createElement("div");
    document.body.appendChild(mounted);
    root = mounted;
    const rows = [chatRowFixture("agent-open"), chatRowFixture("agent-other")];
    m.mount(mounted, { view: () => m(ChatRail, chatRailAttrsFixture({ rows, selectedChatId: "agent-open" })) });
    const classOf = (chatId: string): string =>
      mounted.querySelector(`[data-chat-id="${chatId}"]`)?.getAttribute("class") ?? "";
    expect(classOf("agent-open")).toContain("bg-surface-selected");
    expect(classOf("agent-open")).not.toContain("hover:bg-neutral-hover");
    expect(classOf("agent-other")).not.toContain("bg-surface-selected");
  });

  it("draws an interrupted chat with the error's red dot, and never dims it", () => {
    const rail = mount([chatRowFixture("agent-cut-off", { status: "interrupted" })]);

    const row = rail.querySelector('[data-chat-id="agent-cut-off"]')!;
    expect(row.getAttribute("data-status")).toBe("interrupted");
    expect(dotClassOf("agent-cut-off")).toContain("bg-surface-danger-bold");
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
    mount([main, working, stopped]);
    restartOf(working)();
    m.redraw.sync();
    const question = document.querySelector(".destroy-dialog-btn-destroy")?.closest(".modal-card");
    expect(question?.textContent).toContain("Busy is in the middle of something");
    answerConfirm("cancel");
    expect(verbs.restartChat).not.toHaveBeenCalledWith("agent-working");
    restartOf(working)();
    m.redraw.sync();
    expect(document.querySelector(".destroy-dialog-btn-destroy")?.textContent).toBe("Restart");
    answerConfirm("confirm");
    expect(verbs.restartChat).toHaveBeenCalledWith("agent-working");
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

  it("takes a confirmed chat off the list before the chat app answers, and moves off it when it is on screen", () => {
    verbs.destroyChat.mockReturnValueOnce(new Promise<undefined>(() => undefined));
    const onPick = vi.fn<(chatId: string | null) => void>();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second], selectedChatId: first.chatId, onPick }), first);

    expect(withoutPendingDeletes([first, second])).toEqual([second]);
    expect(onPick).toHaveBeenCalledWith(second.chatId);
    expect(verbs.destroyChat).toHaveBeenCalledWith(first.chatId);
  });

  it("stays on the chat on screen when another one is deleted", () => {
    verbs.destroyChat.mockReturnValueOnce(new Promise<undefined>(() => undefined));
    const onPick = vi.fn<(chatId: string | null) => void>();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second], selectedChatId: first.chatId, onPick }), second);

    expect(withoutPendingDeletes([first, second])).toEqual([first]);
    expect(onPick).not.toHaveBeenCalled();
  });

  it("does nothing when the question is declined", () => {
    verbs.destroyChat.mockClear();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first], selectedChatId: first.chatId }), first, "cancel");

    expect(hasPendingDelete()).toBe(false);
    expect(verbs.destroyChat).not.toHaveBeenCalled();
  });

  it("brings the chat back and says why in a lasting toast naming the chat, with its details, an agent and Try again", async () => {
    mount([first, second]);
    verbs.destroyChat.mockClear();
    verbs.destroyChat.mockRejectedValueOnce(refusal(HttpError, 500, "mngr failed"));
    const onDeleteRefused = vi.fn<() => void>();

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second], onDeleteRefused }), first);
    expect(hasPendingDelete()).toBe(true);

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(withoutPendingDeletes([first, second])).toEqual([first, second]);
    expect(onDeleteRefused).toHaveBeenCalledTimes(1);
    expect(chatToasts.current().map((toast) => [toast.message, toast.isLasting])).toEqual([
      [`Couldn't delete "${first.title}". It's still here.`, true],
    ]);
    expect(latestToast()!.querySelector(".see-details-text")?.textContent).toContain("mngr failed");
    noticeButton("Ask an agent to fix this").click();
    expect(shell.askAgent.mock.lastCall![0]).toContain(`Couldn't delete "${first.title}"`);

    verbs.destroyChat.mockReturnValueOnce(new Promise<undefined>(() => undefined));
    noticeButton("Try again").click();
    expect(isToastUp()).toBe(false);
    expect(verbs.destroyChat).toHaveBeenCalledTimes(2);
    expect(withoutPendingDeletes([first, second])).toEqual([second]);
  });

  it("does not try again to delete a chat that has left the list since", async () => {
    let rows: readonly ChatRow[] = [first, second];
    mount(() => rows);
    verbs.destroyChat.mockClear();
    verbs.destroyChat.mockRejectedValueOnce(refusal(HttpError, 500, "mngr failed"));

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second] }), first);
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    rows = [second];
    m.redraw.sync();

    noticeButton("Try again").click();
    m.redraw.sync();
    expect(isToastUp()).toBe(false);
    expect(verbs.destroyChat).toHaveBeenCalledTimes(1);
  });

  it("names the chat as the list shows it now when Try again is refused too", async () => {
    let rows: readonly ChatRow[] = [first, second];
    mount(() => rows);
    verbs.destroyChat.mockRejectedValueOnce(refusal(HttpError, 500, "mngr failed"));

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second] }), first);
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    rows = [{ ...first, title: "Renamed since" }, second];
    m.redraw.sync();

    verbs.destroyChat.mockRejectedValueOnce(refusal(HttpError, 500, "mngr failed again"));
    noticeButton("Try again").click();
    await vi.waitFor(() => expect(noticeText()).toContain("mngr failed again"));
    expect(noticeText()).toContain(`Couldn't delete "Renamed since".`);
  });

  it("names the chat a delete only partly removed, keeping the chat app's reason behind See details", async () => {
    mount([first, second]);
    verbs.destroyChat.mockRejectedValueOnce(
      new HttpError(
        readFailure({
          status: 500,
          body: {
            detail: "Destroyed the agents of chat 'agent-first', but its folder could not be removed",
            user_facing_message:
              "This chat was only partly deleted: its agent is gone, but its conversation could not be removed. " +
              "If the chat comes back later, delete it again.",
            kind: "partly_deleted",
          },
          rawText: null,
          requestKind: "change",
        }),
      ),
    );

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second] }), first);

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(chatToasts.current().map((toast) => toast.message)).toEqual([
      `"${first.title}" was only partly deleted: its agent is gone, but its conversation couldn't be removed. ` +
        "If it comes back later, delete it again.",
    ]);
    expect(latestToast()!.querySelector(".see-details-text")?.textContent).toContain(
      "its folder could not be removed",
    );
    expect(noticeButton("Ask an agent to fix this")).toBeDefined();
    expect(() => noticeButton("Try again")).toThrow();
  });

  it("says the chat may not have been deleted when nothing answered, with nothing to try again", async () => {
    mount([first, second]);
    verbs.destroyChat.mockRejectedValueOnce(new TypeError("Failed to fetch"));

    deleteFromMenu(chatRailAttrsFixture({ rows: [first, second] }), first);

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(noticeText()).toContain(`The workspace didn't answer. "${first.title}" may not have been deleted.`);
    expect(chatToasts.current()[0]!.message).not.toContain("Failed to fetch");
    expect(() => noticeButton("Try again")).toThrow();
  });
});

describe("ChatRail refused stop", () => {
  it("says so in a lasting toast naming the chat, with its details, an agent and Try again", async () => {
    const row = chatRowFixture("agent-first");
    mount([row]);
    verbs.stopChat.mockRejectedValueOnce(refusal(HttpError, 500, "mngr exited with code 1"));

    const stop = rowMenuRows(chatRailAttrsFixture({ rows: [row] }), row).find(
      (menuRow) => menuRow.kind === "action" && menuRow.key === "stop",
    );
    if (stop?.kind !== "action") throw new Error("no Stop chat row");
    stop.onSelect();

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(chatToasts.current().map((toast) => [toast.message, toast.isLasting])).toEqual([
      [`Couldn't stop "${row.title}". It's still running.`, true],
    ]);
    expect(latestToast()!.querySelector(".see-details-text")?.textContent).toContain("mngr exited with code 1");
    expect(noticeButton("Ask an agent to fix this")).toBeDefined();
    verbs.stopChat.mockClear();
    noticeButton("Try again").click();
    expect(verbs.stopChat).toHaveBeenCalledWith(row.chatId);
  });
});

describe("ChatRail refused rename", () => {
  const first = chatRowFixture("agent-first");
  const second = chatRowFixture("agent-second");

  function renameInPlace(chatId: string, title: string, key: "Enter" | null = "Enter"): HTMLInputElement {
    root!
      .querySelector<HTMLElement>(`.chat-rail-row[data-chat-id="${chatId}"]`)!
      .dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    m.redraw.sync();
    const field = root!.querySelector<HTMLInputElement>(".chat-rail-rename-input")!;
    field.value = title;
    field.dispatchEvent(new Event("input", { bubbles: true }));
    if (key !== null) field.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    m.redraw.sync();
    return field;
  }

  it("says why in a lasting toast naming the chat, whose Try again reopens the field on the name typed", async () => {
    mount([first, second]);
    verbs.renameChat.mockRejectedValueOnce(
      refusal(HttpError, 409, "This chat is switching to Codex and is draining; wait for the switch to finish"),
    );

    renameInPlace(first.chatId, "Taken");
    expect(root!.querySelector(".chat-rail-rename-input")).toBeNull();

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(chatToasts.current().map((toast) => [toast.message, toast.isLasting])).toEqual([
      [`Couldn't rename "${first.title}" to "Taken".`, true],
    ]);
    expect(latestToast()!.querySelector(".see-details-text")?.textContent).toContain(
      "This chat is switching to Codex and is draining; wait for the switch to finish",
    );

    noticeButton("Try again").click();
    m.redraw.sync();
    expect(isToastUp()).toBe(false);
    const field = root!.querySelector<HTMLInputElement>(`[data-chat-id="${first.chatId}"] .chat-rail-rename-input`);
    expect(field?.value).toBe("Taken");
  });

  it("offers an agent for a rename the chat app failed on", async () => {
    mount([first, second]);
    verbs.renameChat.mockRejectedValueOnce(refusal(HttpError, 500, "the index could not be written"));

    renameInPlace(first.chatId, "Taken");

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(noticeText()).toContain(`Couldn't rename "${first.title}" to "Taken".`);
    expect(noticeButton("Ask an agent to fix this")).toBeDefined();
  });

  function renameError(): string | null {
    return root!.querySelector(".chat-rail-rename-error")?.textContent ?? null;
  }

  it("keeps the field open with a line under it when another chat in the list has the name, and sends nothing", () => {
    mount([first, second]);
    verbs.renameChat.mockClear();

    const field = renameInPlace(first.chatId, ` ${second.title.toUpperCase()} `);

    expect(root!.querySelector(".chat-rail-rename-input")).toBe(field);
    expect(renameError()).toBe(`A chat named "${second.title.toUpperCase()}" already exists. Pick another name.`);
    expect(field.getAttribute("aria-invalid")).toBe("true");
    expect(verbs.renameChat).not.toHaveBeenCalled();
    expect(isToastUp()).toBe(false);

    field.value = "Free name";
    field.dispatchEvent(new Event("input", { bubbles: true }));
    m.redraw.sync();
    expect(renameError()).toBeNull();
  });

  it("puts the old name back without sending when the field is escaped or left on a name another chat has", () => {
    mount([first, second]);
    verbs.renameChat.mockClear();

    const escaped = renameInPlace(first.chatId, second.title);
    escaped.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    m.redraw.sync();
    expect(root!.querySelector(".chat-rail-rename-input")).toBeNull();

    const left = renameInPlace(first.chatId, second.title, null);
    left.dispatchEvent(new FocusEvent("blur"));
    m.redraw.sync();
    expect(root!.querySelector(".chat-rail-rename-input")).toBeNull();
    expect(verbs.renameChat).not.toHaveBeenCalled();
    expect(isToastUp()).toBe(false);
  });

  it("reopens the field on the name typed with the line under it when the chat app says the name is taken", async () => {
    mount([first, second]);
    verbs.renameChat.mockRejectedValueOnce(
      refusal(NameTakenError, 409, "A chat named 'Second-chat' already exists; pick another name"),
    );

    renameInPlace(first.chatId, "Second-chat");
    expect(root!.querySelector(".chat-rail-rename-input")).toBeNull();

    await vi.waitFor(() => expect(renameError()).not.toBeNull());
    expect(renameError()).toBe('A chat named "Second-chat" already exists. Pick another name.');
    expect(
      root!.querySelector<HTMLInputElement>(`[data-chat-id="${first.chatId}"] .chat-rail-rename-input`)?.value,
    ).toBe("Second-chat");
    expect(isToastUp()).toBe(false);
  });

  it("says a taken name in a toast when another chat's name is being typed by the time the chat app answers", async () => {
    mount([first, second]);
    const [refuse] = holdRenames(1);

    renameInPlace(first.chatId, "Second-chat");
    const field = renameInPlace(second.chatId, "Half typ", null);
    refuse(refusal(NameTakenError, 409, "A chat named 'Second-chat' already exists; pick another name"));
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());

    expect(root!.querySelector(".chat-rail-rename-input")).toBe(field);
    expect(noticeText()).toContain("A chat named 'Second-chat' already exists; pick another name");
  });

  it("leaves the field closed when Try again's chat has left the list", async () => {
    let rows: readonly ChatRow[] = [first, second];
    mount(() => rows);
    verbs.renameChat.mockRejectedValueOnce(refusal(HttpError, 409, "the name is taken"));

    renameInPlace(first.chatId, "Taken");
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    rows = [second];
    m.redraw.sync();

    noticeButton("Try again").click();
    m.redraw.sync();
    expect(root!.querySelector(".chat-rail-rename-input")).toBeNull();
  });

  it("shows the chat on a phone before Try again opens its field, since only the header can draw it", async () => {
    const onPick = vi.fn<(chatId: string | null) => void>();
    mount([first, second], { isInDrawer: true, selectedChatId: second.chatId, onPick });
    verbs.renameChat.mockRejectedValueOnce(refusal(HttpError, 409, "the name is taken"));

    renameInPlace(first.chatId, "Taken");
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    noticeButton("Try again").click();

    expect(onPick).toHaveBeenCalledWith(first.chatId);
  });

  it("says a taken name in a toast on a phone rather than showing another chat to reopen its field", async () => {
    const onPick = vi.fn<(chatId: string | null) => void>();
    mount([first, second], { isInDrawer: true, selectedChatId: second.chatId, onPick });
    verbs.renameChat.mockRejectedValueOnce(
      refusal(NameTakenError, 409, "A chat named 'Second-chat' already exists; pick another name"),
    );

    renameInPlace(first.chatId, "Second-chat");
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());

    expect(onPick).not.toHaveBeenCalled();
    expect(root!.querySelector(".chat-rail-rename-input")).toBeNull();
    expect(noticeText()).toContain("A chat named 'Second-chat' already exists; pick another name");
  });

  it("leaves the chat on screen when Try again's chat is already shown", async () => {
    const onPick = vi.fn<(chatId: string | null) => void>();
    mount([first, second], { isInDrawer: true, selectedChatId: first.chatId, onPick });
    verbs.renameChat.mockRejectedValueOnce(refusal(HttpError, 409, "the name is taken"));

    renameInPlace(first.chatId, "Taken");
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    onPick.mockClear();
    noticeButton("Try again").click();
    m.redraw.sync();

    expect(onPick).not.toHaveBeenCalled();
    expect(root!.querySelector<HTMLInputElement>(".chat-rail-rename-input")?.value).toBe("Taken");
  });

  it("says it is not known whether the chat was renamed when nothing answered", async () => {
    mount([first, second]);
    verbs.renameChat.mockRejectedValueOnce(new TypeError("Failed to fetch"));

    renameInPlace(first.chatId, "New name");

    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(noticeText()).toContain(
      `The workspace didn't answer. "${first.title}" may not have been renamed to "New name".`,
    );
  });

  it("names a room by its title when its rename or delete is refused", async () => {
    const lounge = chatRowFixture("room-0123456789abcdef", { kind: "room", title: "Lounge" });
    mount([lounge, first]);
    verbs.renameChat.mockRejectedValueOnce(refusal(HttpError, 409, "the name is taken"));

    renameInPlace(lounge.chatId, "Hall");
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(noticeText()).toContain(`Couldn't rename "Lounge" to "Hall".`);

    verbs.destroyChat.mockRejectedValueOnce(refusal(HttpError, 500, "mngr failed"));
    deleteFromMenu(chatRailAttrsFixture({ rows: [lounge, first] }), lounge);
    await vi.waitFor(() => expect(noticeText()).not.toBeNull());
    expect(noticeText()).toContain(`Couldn't delete "Lounge".`);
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

describe("ChatRail right-click", () => {
  let uninstall: (() => void) | null = null;
  afterEach(() => {
    uninstall?.();
    uninstall = null;
  });

  /** The rail over two chats, under the root's element menu wired as the root wires it. */
  function mountUnderElementMenu(hasNativeMenu = false): { openElsewhere: ReturnType<typeof vi.fn> } {
    const attrs = chatRailAttrsFixture({ rows: [chatRowFixture("agent-1"), chatRowFixture("agent-2")] });
    const mounted = document.createElement("div");
    document.body.appendChild(mounted);
    root = mounted;
    m.mount(mounted, { view: () => m(ChatRail, attrs) });
    const openElsewhere = vi.fn();
    uninstall = installElementContextMenu({
      draft: () => undefined,
      isDraftAvailable: () => true,
      openLink: () => undefined,
      hasNativeMenu: () => hasNativeMenu,
      ...railContextMenuRoutes(() => attrs, openElsewhere),
    });
    return { openElsewhere };
  }

  function rightClick(element: Element): MouseEvent {
    const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 20, clientY: 30 });
    element.dispatchEvent(event);
    m.redraw.sync();
    return event;
  }

  it("opens the row's own menu, its verbs then the element menu's rows, and leaves the rest of the rail elsewhere", () => {
    const { openElsewhere } = mountUnderElementMenu();
    expect(rightClick(root!.querySelector('[data-chat-id="agent-2"]')!).defaultPrevented).toBe(true);
    const keys = [...document.querySelectorAll(".chat-rail-menu [data-menu-row]")].map((row) =>
      row.getAttribute("data-menu-row"),
    );
    expect(keys.slice(0, 2)).toEqual(["rename", "make-main"]);
    expect(keys).toContain("delete");
    expect(keys.slice(-3)).toEqual(["copy-reference", "explain-element", "modify-element"]);
    expect(openElsewhere).not.toHaveBeenCalled();
    rightClick(root!.querySelector(".chat-rail")!);
    expect(openElsewhere).toHaveBeenCalledTimes(1);
  });

  it("leaves a right-click in a row's rename field to the field, without the row's verbs", () => {
    const { openElsewhere } = mountUnderElementMenu();
    root!.querySelector('[data-chat-id="agent-2"]')!.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    m.redraw.sync();
    const field = root!.querySelector<HTMLInputElement>('[data-chat-id="agent-2"] .chat-rail-rename-input')!;
    rightClick(field);
    expect(document.querySelector(".chat-rail-menu")).toBeNull();
    expect(openElsewhere).toHaveBeenCalledTimes(1);
    const [rows] = openElsewhere.mock.calls[0] as [{ key?: string }[]];
    expect(rows.map((row) => row.key)).not.toContain("rename");
    field.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  });

  it("where the desktop app draws a native menu, still opens a row's own menu, and leaves its rename field to the app", () => {
    const { openElsewhere } = mountUnderElementMenu(true);
    expect(rightClick(root!.querySelector('[data-chat-id="agent-2"]')!).defaultPrevented).toBe(true);
    expect(document.querySelector('.chat-rail-menu [data-menu-row="rename"]')).not.toBeNull();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    m.redraw.sync();
    root!.querySelector('[data-chat-id="agent-2"]')!.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    m.redraw.sync();
    const field = root!.querySelector<HTMLInputElement>('[data-chat-id="agent-2"] .chat-rail-rename-input')!;
    expect(rightClick(field).defaultPrevented).toBe(false);
    expect(openElsewhere).not.toHaveBeenCalled();
    field.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  });
});
