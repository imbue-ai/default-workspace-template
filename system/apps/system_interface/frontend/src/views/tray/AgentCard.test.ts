// @vitest-environment jsdom
import "../../testing/dom";
import { unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { mountMenuRows } from "../../testing/menuRows";

import { afterEach, describe, expect, it, vi } from "vitest";

import { avatarStateRecord } from "../../testing/records";
import { agentCardRows } from "./AgentCard";
import type { AgentCardAttrs } from "./AgentCard";

function render(overrides: Partial<AgentCardAttrs> = {}): HTMLElement {
  const attrs: AgentCardAttrs = {
    avatar: avatarStateRecord({ status: { mood: "working", is_stale: false } }),
    workspaceName: "Atlas",
    workingOn: [{ chat_id: "agent-1", title: "Main chat", status: "working", kind: "agent" }],
    needsYou: [{ chat_id: "agent-2", title: "Deploy", status: "attention", kind: "agent" }],
    onChangeAvatar: vi.fn(),
    onFloat: vi.fn(),
    onOpenChat: vi.fn(),
    ...overrides,
  };
  return mountMenuRows(() => agentCardRows(attrs));
}

/** The labels of the card's sections and rows, in order. */
function outline(root: HTMLElement): string[] {
  return Array.from(root.querySelectorAll<HTMLElement>('[data-menu-part="section"], [data-menu-row]')).map(
    (element) =>
      element.hasAttribute("data-menu-row")
        ? `row:${element.getAttribute("data-menu-row")}`
        : `§${element.textContent}`,
  );
}

afterEach(() => {
  unmountViews();
});

describe("agentCardRows", () => {
  it("shows the workspace name, Working, the chats under Working on and Needs you, and the actions", () => {
    const onChangeAvatar = vi.fn();
    const onFloat = vi.fn();
    const onOpenChat = vi.fn();
    const root = render({ onChangeAvatar, onFloat, onOpenChat });
    expect(root.querySelector("[data-tray-card-name]")?.textContent).toBe("Atlas");
    expect(root.querySelector("[data-tray-card-status]")?.textContent).toBe("Working");
    expect(outline(root)).toEqual([
      "row:agent",
      "§Working on",
      "row:chat:agent-1",
      "§Needs you",
      "row:chat:agent-2",
      "row:change-avatar",
      "row:float",
    ]);
    expect(root.querySelector('[data-menu-row="chat:agent-1"]')?.textContent).toBe("Main chat");
    (root.querySelector('[data-menu-row="chat:agent-2"]') as HTMLElement).click();
    expect(onOpenChat).toHaveBeenCalledWith("agent-2");
    (root.querySelector('[data-menu-row="change-avatar"]') as HTMLElement).click();
    expect(onChangeAvatar).toHaveBeenCalledTimes(1);
    expect(root.querySelector('[data-menu-row="change-avatar"]')?.textContent).toBe("Change avatar...");
    (root.querySelector('[data-menu-row="float"]') as HTMLElement).click();
    expect(onFloat).toHaveBeenCalledTimes(1);
  });

  it("reads Idle with no chat sections when nothing is doing", () => {
    const root = render({ avatar: avatarStateRecord(), workingOn: [], needsYou: [] });
    expect(root.querySelector("[data-tray-card-status]")?.textContent).toBe("Idle");
    expect(outline(root)).toEqual(["row:agent", "row:change-avatar", "row:float"]);
  });
});
