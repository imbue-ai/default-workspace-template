// @vitest-environment jsdom
//
// ``mountToast`` on a real (jsdom) page framed by a stand-in shell: the lasting toast it draws as the shell greets the
// page and answers its ask, and what it posts to the shell.

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SHELL_ASK_AGENT,
  SHELL_ASK_AGENT_RESULT,
  SHELL_HANDSHAKE,
  SHELL_REPORT_BUG,
  agentFixTask,
  connectToShell,
  mountToast,
} from "./app_contract";
import type { AgentFixRequest, MountedToast, ShellConnection, ShownFailure } from "./app_contract";
import { drawnIcon } from "./testing/icons";

const HANDSHAKE = { type: SHELL_HANDSHAKE, clientId: "client-1", windowId: "win-1", shellId: "shell-1" };

const FAILURE: ShownFailure = {
  message: "A new terminal couldn't be opened.",
  details: "HTTP 500 tmux refused new-session",
  isHelpOwed: true,
};
const REQUEST: AgentFixRequest = { whatFailed: "A new terminal couldn't be opened", details: FAILURE.details };

let connection: ShellConnection | null = null;

afterEach(() => {
  connection?.disconnect();
  connection = null;
  Object.defineProperty(window, "parent", { value: window, configurable: true });
  document.body.replaceChildren();
});

interface Mounted {
  readonly parent: { postMessage: ReturnType<typeof vi.fn> };
  readonly root: HTMLElement;
  readonly toast: MountedToast;
}

/** A toast host on a page a spy parent frames, redrawn on each handshake as a page does. */
function mounted(): Mounted {
  const parent = { postMessage: vi.fn() };
  Object.defineProperty(window, "parent", { value: parent, configurable: true });
  const root = document.createElement("div");
  document.body.append(root);
  let toast: MountedToast | null = null;
  connection = connectToShell({ onHandshake: () => toast?.redraw() });
  toast = mountToast(root, connection);
  return { parent, root, toast };
}

function greet(parent: unknown, fields: Record<string, unknown> = {}): void {
  window.dispatchEvent(new MessageEvent("message", { data: { ...HANDSHAKE, ...fields }, source: parent as Window }));
}

function answerLastAsk(parent: Mounted["parent"], fields: Record<string, unknown>): Promise<void> {
  const [asked] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
  window.dispatchEvent(
    new MessageEvent("message", {
      data: { type: SHELL_ASK_AGENT_RESULT, requestId: asked.requestId, ...fields },
      source: parent as unknown as Window,
    }),
  );
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** The words of the toast's buttons, its close control left out. */
function actionLabels(root: HTMLElement): string[] {
  return Array.from(root.querySelectorAll(".toast-actions button")).map((button) => button.textContent ?? "");
}

function button(root: HTMLElement, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll("button")).find((candidate) => candidate.textContent === label);
  if (found === undefined) throw new Error(`no button reads ${label}`);
  return found;
}

describe("mountToast", () => {
  it("raises one lasting toast in a live region that stays mounted, and its close button takes it down", () => {
    const { root, toast } = mounted();
    expect([root.getAttribute("role"), root.getAttribute("aria-live")]).toEqual(["status", "polite"]);
    expect(root.children).toHaveLength(0);

    toast.show({ failure: FAILURE, request: REQUEST });
    const drawn = root.querySelector(".toast.toast--lasting")!;
    expect(drawn.querySelector(".toast-message")?.textContent).toBe(FAILURE.message);
    expect(drawn.querySelector(".see-details pre")?.textContent).toBe(FAILURE.details);
    // No shell has greeted the page yet, and no bug report can open: nothing but the close button.
    expect(actionLabels(root)).toEqual([]);

    root.querySelector<HTMLButtonElement>('[aria-label="Dismiss"]')!.click();
    expect(root.children).toHaveLength(0);
    expect(root.getAttribute("aria-live")).toBe("polite");
  });

  it("asks an agent once a shell greets the page, pending until answered, and keeps the toast up after", async () => {
    const { parent, root, toast } = mounted();
    toast.show({ failure: FAILURE, request: REQUEST });
    greet(parent, { canReportBug: true });
    // The agent is the remedy: no Report a bug beside it, though the shell could open one.
    expect(actionLabels(root)).toEqual(["Ask an agent to fix this"]);

    button(root, "Ask an agent to fix this").click();
    const asks = parent.postMessage.mock.calls
      .map(([message]) => message as Record<string, unknown>)
      .filter((message) => message.type === SHELL_ASK_AGENT);
    expect(asks.map((asked) => asked.text)).toEqual([agentFixTask(REQUEST)]);
    const pending = root.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!;
    expect([pending.textContent, pending.disabled]).toEqual(["Asking an agent…", true]);

    // The shell toasts a refused ask; this toast draws nothing of it and stays up for another try.
    await answerLastAsk(parent, {
      isOpened: false,
      failure: { message: "Chat couldn't open that.", details: "HTTP 500", isHelpOwed: true },
    });
    expect(actionLabels(root)).toEqual(["Ask an agent to fix this"]);
    expect(root.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.disabled).toBe(false);
    expect(root.textContent).not.toContain("Chat couldn't open that.");
  });

  it("offers Report a bug, with the bug icon, in place of the agent where none can be asked", () => {
    const { parent, root, toast } = mounted();
    toast.show({ failure: FAILURE, isAgentWithheld: true });
    greet(parent);
    expect(actionLabels(root)).toEqual([]);
    greet(parent, { canReportBug: true });
    expect(actionLabels(root)).toEqual(["Report a bug"]);
    const report = button(root, "Report a bug");
    expect(drawnIcon(report)).toBe("bug");
    report.click();
    expect(parent.postMessage).toHaveBeenLastCalledWith(
      { type: SHELL_REPORT_BUG, message: FAILURE.message, details: FAILURE.details },
      "*",
    );
    // A button that hands the failure on leaves the toast up.
    expect(root.querySelector(".toast")).not.toBeNull();
  });

  it("leads with the page's action, which takes the toast down as it runs, and offers no remedy where none is owed", () => {
    const { parent, root, toast } = mounted();
    const retries: string[] = [];
    toast.show({
      failure: {
        message: "The workspace didn't answer. This may not have gone through.",
        details: null,
        isHelpOwed: false,
      },
      action: { label: "Try again", onclick: () => retries.push("retry") },
    });
    greet(parent, { canReportBug: true });
    expect(actionLabels(root)).toEqual(["Try again"]);
    expect(root.querySelector(".see-details")).toBeNull();

    button(root, "Try again").click();
    expect(retries).toEqual(["retry"]);
    expect(root.children).toHaveLength(0);
  });

  it("draws its first button primary and the rest secondary, in the dark surface's pair, none bare", () => {
    const { parent, root, toast } = mounted();
    const variants = (): (string | undefined)[] =>
      Array.from(root.querySelectorAll<HTMLButtonElement>(".toast-actions button"), (drawn) => drawn.dataset.variant);
    toast.show({ failure: FAILURE, request: REQUEST, action: { label: "Try again", onclick: () => undefined } });
    greet(parent);
    expect([actionLabels(root), variants()]).toEqual([
      ["Try again", "Ask an agent to fix this"],
      ["primary-inverse", "secondary-inverse"],
    ]);

    // With no way out of its own, the remedy leads.
    toast.show({ failure: FAILURE, request: REQUEST });
    expect([actionLabels(root), variants()]).toEqual([["Ask an agent to fix this"], ["primary-inverse"]]);
  });

  it("goes once the shell has delivered its ask", async () => {
    const { parent, root, toast } = mounted();
    toast.show({ failure: FAILURE, request: REQUEST });
    greet(parent);
    button(root, "Ask an agent to fix this").click();

    await answerLastAsk(parent, { isOpened: true });
    expect(root.children).toHaveLength(0);
  });

  it("leaves a later toast up when an earlier one's ask is delivered", async () => {
    const { parent, root, toast } = mounted();
    toast.show({ failure: FAILURE, request: REQUEST });
    greet(parent);
    button(root, "Ask an agent to fix this").click();
    toast.show({ failure: { ...FAILURE, message: "Another failure." } });

    await answerLastAsk(parent, { isOpened: true });
    expect(root.querySelector(".toast-message")?.textContent).toBe("Another failure.");
  });

  it("replaces the toast up with the next one", () => {
    const { root, toast } = mounted();
    toast.show({ failure: FAILURE });
    toast.show({ failure: { ...FAILURE, message: "Another failure." } });
    expect(Array.from(root.querySelectorAll(".toast-message"), (message) => message.textContent)).toEqual([
      "Another failure.",
    ]);
  });
});
