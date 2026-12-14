// @vitest-environment jsdom
//
// ``mountFailureState`` on a real (jsdom) page framed by a stand-in shell: what it draws as the shell greets the page
// and answers its ask, and what it posts to the shell.

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SHELL_ASK_AGENT,
  SHELL_ASK_AGENT_RESULT,
  SHELL_HANDSHAKE,
  SHELL_REPORT_BUG,
  agentFixTask,
  connectToShell,
  mountFailureState,
} from "./app_contract";
import type {
  AgentFixRequest,
  MountedFailureState,
  PageFailureState,
  ShellConnection,
  ShownFailure,
} from "./app_contract";
import { drawnIcon } from "./testing/icons";

const HANDSHAKE = { type: SHELL_HANDSHAKE, clientId: "client-1", windowId: "win-1", shellId: "shell-1" };

const PAGE_FAILURE: ShownFailure = {
  message: "Docs isn't available right now.",
  details: "Its built files are missing.",
  isHelpOwed: true,
};
const REQUEST: AgentFixRequest = {
  whatFailed: PAGE_FAILURE.message,
  details: PAGE_FAILURE.details,
  instruction: "Rebuild it, then tell the user what was wrong and what you changed.",
};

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
}

/** ``state`` on a page a spy parent frames, redrawn on each handshake as a page does. */
function mounted(state: PageFailureState): Mounted {
  const parent = { postMessage: vi.fn() };
  Object.defineProperty(window, "parent", { value: parent, configurable: true });
  const root = document.createElement("div");
  document.body.append(root);
  let drawn: MountedFailureState | null = null;
  connection = connectToShell({ onHandshake: () => drawn?.redraw() });
  drawn = mountFailureState(root, connection, state);
  return { parent, root };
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

function buttons(root: HTMLElement): string[] {
  return Array.from(root.querySelectorAll("button")).map((button) => button.textContent ?? "");
}

function button(root: HTMLElement, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll("button")).find((candidate) => candidate.textContent === label);
  if (found === undefined) throw new Error(`no button reads ${label}`);
  return found;
}

describe("mountFailureState", () => {
  it("draws one sentence and its details as the page kit's failure state, and the page's own way out", () => {
    const reloads: string[] = [];
    const { root } = mounted({
      failure: PAGE_FAILURE,
      action: { label: "Reload", onclick: () => reloads.push("reload") },
    });
    const state = root.querySelector(".failure-state")!;
    expect(state.classList.contains("failure-state--inline")).toBe(false);
    expect(state.querySelectorAll("p")).toHaveLength(1);
    expect(state.querySelector(".failure-state-message")?.textContent).toBe(PAGE_FAILURE.message);
    expect(state.querySelector(".see-details pre")?.textContent).toBe(PAGE_FAILURE.details);
    // No shell has greeted the page yet, and no bug report can open: only the page's own way out.
    expect(buttons(root)).toEqual(["Reload"]);
    const reload = button(root, "Reload");
    expect(reload.dataset.size).toBe("sm");
    reload.click();
    expect(reloads).toEqual(["reload"]);
  });

  it("asks an agent once a shell greets the page, pending until the shell answers, and draws no refusal", async () => {
    const { parent, root } = mounted({
      failure: PAGE_FAILURE,
      request: REQUEST,
      askLabel: "Ask an agent to rebuild it",
    });
    greet(parent, { canReportBug: true });
    expect(buttons(root)).toEqual(["Ask an agent to rebuild it"]);

    button(root, "Ask an agent to rebuild it").click();
    const asks = parent.postMessage.mock.calls
      .map(([message]) => message as Record<string, unknown>)
      .filter((message) => message.type === SHELL_ASK_AGENT);
    expect(asks).toHaveLength(1);
    expect(asks[0].text).toBe(agentFixTask(REQUEST));
    expect("showsOutcome" in asks[0]).toBe(false);
    const pending = root.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!;
    expect([pending.textContent, pending.disabled]).toEqual(["Asking an agent…", true]);

    // The shell toasts a refused ask; the page draws nothing of it.
    await answerLastAsk(parent, {
      isOpened: false,
      failure: { message: "Chat couldn't open that.", details: "HTTP 500", isHelpOwed: true },
    });
    expect(buttons(root)).toEqual(["Ask an agent to rebuild it"]);
    expect(root.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.disabled).toBe(false);
    expect(root.querySelectorAll("p")).toHaveLength(1);
    expect(root.textContent).not.toContain("Chat couldn't open that.");
  });

  it("offers Report a bug, with the bug icon, in place of the agent where none can be asked", () => {
    const { parent, root } = mounted({ failure: PAGE_FAILURE, isAgentWithheld: true, inline: true });
    greet(parent);
    expect(buttons(root)).toEqual([]);
    greet(parent, { canReportBug: true });
    expect(buttons(root)).toEqual(["Report a bug"]);
    expect(root.querySelector(".failure-state--inline")).not.toBeNull();
    const report = button(root, "Report a bug");
    expect(drawnIcon(report)).toBe("bug");
    report.click();
    expect(parent.postMessage).toHaveBeenLastCalledWith(
      { type: SHELL_REPORT_BUG, message: PAGE_FAILURE.message, details: PAGE_FAILURE.details },
      "*",
    );
  });

  it("offers no remedy for a failure that owes no help, and leaves out an empty See details and buttons row", () => {
    const { parent, root } = mounted({
      failure: { message: "The workspace didn't answer. Try again in a moment.", details: null, isHelpOwed: false },
    });
    greet(parent, { canReportBug: true });
    expect(buttons(root)).toEqual([]);
    expect(root.querySelector(".see-details")).toBeNull();
    expect(root.querySelector(".failure-state-actions")).toBeNull();
  });

  it("makes its first button primary and the rest secondary, the way out leading, in the dark pair with onInverse", () => {
    const reload = { label: "Reload", onclick: () => undefined };
    const cases: readonly [Partial<PageFailureState>, readonly string[]][] = [
      [{ action: reload }, ["primary", "secondary"]],
      [{}, ["primary"]],
      [{ action: reload, onInverse: true }, ["primary-inverse", "secondary-inverse"]],
      [{ onInverse: true }, ["primary-inverse"]],
      [{ action: reload, moreActions: [reload, reload] }, ["primary", "secondary", "secondary", "secondary"]],
      [{ moreActions: [reload], onInverse: true }, ["primary-inverse", "secondary-inverse"]],
    ];
    for (const [options, variants] of cases) {
      const { parent, root } = mounted({ failure: PAGE_FAILURE, ...options });
      greet(parent);
      const drawn = Array.from(root.querySelectorAll("button"), (drawnButton) => drawnButton.dataset.variant);
      expect(drawn, JSON.stringify(options)).toEqual(variants);
      expect(root.querySelector(".failure-state")?.classList.contains("failure-state--inverse")).toBe(
        options.onInverse === true,
      );
      connection?.disconnect();
      document.body.replaceChildren();
    }
  });
});
