// @vitest-environment jsdom
/**
 * The phone layout's header: its kebab offers the chat on screen what a right-click on its row in the list does;
 * with the drawer open over it, a rename is the row's alone. Under a mouse the bar is denser than a touchscreen's.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

const verbs = vi.hoisted(() => ({
  stopChat: vi.fn(async (_chatId: string) => undefined),
  startChat: vi.fn(async (_chatId: string) => undefined),
  restartChat: vi.fn(async (_chatId: string) => undefined),
  renameChat: vi.fn(async (_chatId: string, _title: string) => undefined),
  makeMainChat: vi.fn(async (_chatId: string) => undefined),
  // A delete still under way: it never settles within the test.
  destroyChat: vi.fn((_chatId: string) => new Promise<undefined>(() => undefined)),
}));
vi.mock("./verbs", async (importActual) => ({ ...(await importActual<typeof import("./verbs")>()), ...verbs }));

import m from "mithril";
import { ChatDrawer } from "./ChatDrawer";
import { ChatHeader } from "./ChatHeader";
import { chatRailAttrsFixture } from "./chatRailAttrsFixture";
import { chatRowFixture } from "./chatRowFixture";
import { RootConfirmView } from "./rootConfirm";
import type { ChatRow } from "./rows";

// The workspace's only chat, so its main chat too.
const ONLY_CHAT: ChatRow = chatRowFixture("agent-1", { title: "Plan the launch", isMain: true });

let root: HTMLElement | null = null;

afterEach(() => {
  if (root !== null) {
    m.mount(root, null);
    root.remove();
    root = null;
  }
  vi.restoreAllMocks();
});

describe("the chat header", () => {
  it("offers the row's verbs, and moves off the only chat as its delete starts", () => {
    root = document.createElement("div");
    document.body.appendChild(root);
    const onPick = vi.fn<(chatId: string | null) => void>();
    const context = chatRailAttrsFixture({ rows: [ONLY_CHAT], selectedChatId: ONLY_CHAT.chatId, onPick });
    m.mount(root, {
      view: () => [
        m(ChatHeader, { row: ONLY_CHAT, context, isListOpen: false, onOpenList: () => undefined, isTouch: true }),
        m(RootConfirmView),
      ],
    });

    root.querySelector<HTMLElement>("[data-chat-header-menu]")?.click();
    m.redraw.sync();
    // What a right-click on the chat's row in the list offers: its verbs, then the reference rows.
    const menuRows = [...document.querySelectorAll<HTMLElement>(".chat-header-menu [data-menu-row]")];
    expect(menuRows.map((menuRow) => menuRow.getAttribute("data-menu-row"))).toEqual([
      "rename",
      "restart",
      "delete",
      "copy-reference",
      "explain-element",
      "modify-element",
    ]);
    document.querySelector<HTMLElement>('.chat-header-menu [data-menu-row="delete"]')?.click();
    m.redraw.sync();
    expect(verbs.destroyChat).not.toHaveBeenCalled();
    document.querySelector<HTMLElement>(".destroy-dialog-btn-destroy")?.click();
    m.redraw.sync();

    expect(verbs.destroyChat).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith(null);
  });

  it("offers a chat that is still starting its rename and delete, and nothing to stop", () => {
    const starting: ChatRow = {
      ...ONLY_CHAT,
      chatId: "agent-3",
      agentIds: [],
      status: "working",
      kind: "provisional",
    };
    root = document.createElement("div");
    document.body.appendChild(root);
    const context = chatRailAttrsFixture({ rows: [starting], selectedChatId: starting.chatId });
    m.mount(root, {
      view: () =>
        m(ChatHeader, { row: starting, context, isListOpen: false, onOpenList: () => undefined, isTouch: true }),
    });

    root.querySelector<HTMLElement>("[data-chat-header-menu]")?.click();
    m.redraw.sync();

    const menuRows = [...document.querySelectorAll<HTMLElement>(".chat-header-menu [data-menu-row]")];
    expect(menuRows.map((menuRow) => menuRow.getAttribute("data-menu-row")).slice(0, 2)).toEqual(["rename", "delete"]);
  });

  it("leaves a rename begun in the open drawer to the drawer's row", () => {
    root = document.createElement("div");
    document.body.appendChild(root);
    const rail = chatRailAttrsFixture({
      rows: [ONLY_CHAT],
      selectedChatId: ONLY_CHAT.chatId,
      isInDrawer: true,
      isTouch: true,
    });
    m.mount(root, {
      view: () => [
        m(ChatHeader, {
          row: ONLY_CHAT,
          context: rail,
          isListOpen: true,
          onOpenList: () => undefined,
          isTouch: true,
        }),
        m(ChatDrawer, { rail, isCovered: false, onDismiss: () => undefined }),
      ],
    });

    root.querySelector<HTMLElement>(`[data-chat-row-menu="${ONLY_CHAT.chatId}"]`)?.click();
    m.redraw.sync();
    document.querySelector<HTMLElement>('.chat-rail-menu [data-menu-row="rename"]')?.click();
    m.redraw.sync();

    const fields = root.querySelectorAll<HTMLInputElement>(".chat-rail-rename-input");
    expect(fields).toHaveLength(1);
    expect(fields[0].closest("[data-chat-drawer]")).not.toBeNull();
    expect(document.activeElement).toBe(fields[0]);
    expect(verbs.renameChat).not.toHaveBeenCalled();
  });

  it.each([
    {
      device: "a touchscreen",
      isTouch: true,
      height: "h-control-touch",
      otherHeight: "h-control-md",
      buttonSize: "size-control-touch",
    },
    {
      device: "a mouse",
      isTouch: false,
      height: "h-control-md",
      otherHeight: "h-control-touch",
      buttonSize: "size-control-sm",
    },
  ])("is $height with $buttonSize buttons under $device", ({ isTouch, height, otherHeight, buttonSize }) => {
    root = document.createElement("div");
    document.body.appendChild(root);
    const context = chatRailAttrsFixture();
    m.mount(root, {
      view: () => m(ChatHeader, { row: null, context, isListOpen: false, onOpenList: () => undefined, isTouch }),
    });

    const bar = root.querySelector<HTMLElement>(".chat-header");
    expect(bar?.classList.contains(height)).toBe(true);
    expect(bar?.classList.contains(otherHeight)).toBe(false);
    expect(bar?.querySelector(".chat-header-list")?.classList.contains(buttonSize)).toBe(true);
  });
});
