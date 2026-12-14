// @vitest-environment jsdom
//
// The failure buttons over a real connection: the shell is a spy parent whose handshakes arrive as real
// MessageEvents, and a press is read off what the page posted to it.

import "../testing/dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import m from "mithril";
import {
  SHELL_HANDSHAKE,
  SHELL_REPORT_BUG,
  SHELL_ASK_AGENT,
  SHELL_ASK_AGENT_RESULT,
  connectToShell,
} from "../app_contract";
import type { ShellConnection, ShownFailure } from "../app_contract";
import { AskAgentToFixButton, FailureRemedies, FailureState, ReportBugButton } from "./FailureButtons";
import { drawnIcon } from "../testing/icons";

const HANDSHAKE = { type: SHELL_HANDSHAKE, clientId: "client-1", windowId: "win-1", desktopId: "home", app: "docs" };
const FAILURE = { whatFailed: "Docs couldn't open that", details: "HTTP 502\nboom" };

let connection: ShellConnection | null = null;
let root: HTMLElement;

interface SpyParent {
  readonly postMessage: ReturnType<typeof vi.fn>;
}

function framed(): SpyParent {
  const parent = { postMessage: vi.fn() };
  Object.defineProperty(window, "parent", { value: parent, configurable: true });
  return parent;
}

function handshake(parent: unknown, extra: Record<string, unknown> = {}): void {
  window.dispatchEvent(new MessageEvent("message", { data: { ...HANDSHAKE, ...extra }, source: parent as Window }));
}

/** A page a shell frames and has greeted (``greeting`` over the plain handshake), drawn into a fresh root: the spy
 *  parent and the page's connection. */
function greetedPage(greeting: Record<string, unknown> = {}): { parent: SpyParent; live: ShellConnection } {
  root = document.createElement("div");
  const parent = framed();
  const live = connectToShell({});
  connection = live;
  handshake(parent, greeting);
  return { parent, live };
}

/** Answer the ``shell:ask-agent`` the page posted last as the shell would, then let the button take the answer. */
async function answerLastAsk(parent: SpyParent, reply: Record<string, unknown>): Promise<void> {
  const [asked] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
  window.dispatchEvent(
    new MessageEvent("message", {
      data: { type: SHELL_ASK_AGENT_RESULT, requestId: asked.requestId, ...reply },
      source: parent as unknown as Window,
    }),
  );
  await new Promise<void>((resolve) => setTimeout(resolve, 0));
}

function render(view: m.Children): HTMLButtonElement | null {
  m.render(root, view);
  return root.querySelector("button");
}

afterEach(() => {
  connection?.disconnect();
  connection = null;
  Object.defineProperty(window, "parent", { value: window, configurable: true });
});

describe("Ask an agent to fix this", () => {
  it("renders nothing until a shell frames the page, then asks an agent about the failure on press", () => {
    root = document.createElement("div");
    expect(render(m(AskAgentToFixButton, { connection: null, failure: FAILURE }))).toBeNull();

    const parent = framed();
    const live = connectToShell({});
    connection = live;
    const view = (): m.Children => m(AskAgentToFixButton, { connection: live, failure: FAILURE });
    expect(render(view())).toBeNull();

    handshake(parent);
    const button = render(view());
    expect(button?.textContent).toBe("Ask an agent to fix this");
    button?.click();
    const [message] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(message.type).toBe(SHELL_ASK_AGENT);
    expect(message.text).toContain("HTTP 502\nboom");
  });

  it("reads Asking an agent and stays disabled until the shell answers, then comes back, drawing no refusal", async () => {
    const { parent, live } = greetedPage({ canReportBug: true });
    const view = (): m.Children => m(AskAgentToFixButton, { connection: live, failure: FAILURE });

    render(view())?.click();
    const [request] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(request.type).toBe(SHELL_ASK_AGENT);
    expect("showsOutcome" in request).toBe(false);
    const pending = render(view());
    expect(pending?.textContent).toBe("Asking an agent…");
    expect(pending?.disabled).toBe(true);
    const sent = parent.postMessage.mock.calls.length;
    pending?.click();
    expect(parent.postMessage.mock.calls.length).toBe(sent);

    // The shell toasts a refused ask; the page draws nothing of it.
    await answerLastAsk(parent, {
      isOpened: false,
      failure: { message: "Chat couldn't open that. Try again.", details: "HTTP 500", isHelpOwed: true },
    });
    const failed = render(view());
    expect(failed?.textContent).toBe("Ask an agent to fix this");
    expect(failed?.disabled).toBe(false);
    expect(root.textContent).toBe("Ask an agent to fix this");
  });

  it("comes back once a restarted shell's handshake settles its ask as not answered", async () => {
    const { parent, live } = greetedPage({ shellId: "shell-1" });
    const view = (): m.Children => m(AskAgentToFixButton, { connection: live, failure: FAILURE });
    render(view())?.click();
    expect(render(view())?.disabled).toBe(true);
    handshake(parent, { shellId: "shell-2" });
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
    expect(render(view())?.disabled).toBe(false);
  });

  it("renders nothing on a page opened on its own", () => {
    root = document.createElement("div");
    connection = connectToShell({});
    expect(render(m(AskAgentToFixButton, { connection, failure: FAILURE }))).toBeNull();
  });
});

describe("Report a bug", () => {
  it("appears once the shell's handshake says Imbue Studio opens a bug report, and sends the shell its failure", () => {
    root = document.createElement("div");
    const parent = framed();
    const live = connectToShell({});
    connection = live;
    const failure = {
      message: "Docs couldn't open that. Try again.",
      details: "HTTP 502",
    };
    const view = (): m.Children => m(ReportBugButton, { connection: live, failure });

    handshake(parent);
    expect(render(view())).toBeNull();

    // The capabilities reached the shell after this page loaded: it hands the page a fresh handshake.
    handshake(parent, { canReportBug: true });
    const button = render(view());
    expect(button?.textContent).toBe("Report a bug");
    expect(drawnIcon(button)).toBe("bug");
    button?.click();
    expect(parent.postMessage).toHaveBeenLastCalledWith({ type: SHELL_REPORT_BUG, ...failure }, "*");

    handshake(parent, { canReportBug: false });
    expect(render(view())).toBeNull();
  });
});

describe("FailureRemedies", () => {
  const OWES_HELP: ShownFailure = {
    message: "Docs couldn't save. Try again.",
    details: "HTTP 500",
    isHelpOwed: true,
  };

  function labels(): (string | null)[] {
    return Array.from(root.querySelectorAll("button")).map((button) => button.textContent);
  }

  it("offers an agent, and no Report a bug beside it, for a failure that owes help", () => {
    const { parent, live } = greetedPage({ canReportBug: true });
    m.render(root, m(FailureRemedies, { connection: live, failure: OWES_HELP }));
    expect(labels()).toEqual(["Ask an agent to fix this"]);

    root.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.click();
    const [asked] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(asked.type).toBe(SHELL_ASK_AGENT);
    expect(asked.text).toContain(OWES_HELP.message);
    expect(asked.text).toContain("HTTP 500");
  });

  it("offers nothing for a failure that owes no help, and Report a bug in the agent's place where one is withheld", () => {
    const { live } = greetedPage({ canReportBug: true });
    m.render(root, m(FailureRemedies, { connection: live, failure: { ...OWES_HELP, isHelpOwed: false } }));
    expect(labels()).toEqual([]);

    m.render(root, m(FailureRemedies, { connection: live, failure: OWES_HELP, isAgentWithheld: true }));
    expect(labels()).toEqual(["Report a bug"]);
  });

  it("offers nothing on a page no shell frames, where no handshake says a bug report can open", () => {
    root = document.createElement("div");
    connection = connectToShell({});
    m.render(root, m(FailureRemedies, { connection, failure: OWES_HELP }));
    expect(labels()).toEqual([]);
    m.render(root, m(FailureRemedies, { connection, failure: OWES_HELP, isAgentWithheld: true }));
    expect(labels()).toEqual([]);
  });

  it("asks the agent what the surface names, under its own words", () => {
    const { parent, live } = greetedPage();
    const request = { whatFailed: "Docs isn't built", details: null, instruction: "Rebuild it." };
    m.render(
      root,
      m(FailureRemedies, { connection: live, failure: OWES_HELP, request, askLabel: "Ask an agent to rebuild it" }),
    );
    expect(labels()).toEqual(["Ask an agent to rebuild it"]);
    root.querySelector<HTMLButtonElement>(".ask-agent-to-fix")!.click();
    const [asked] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(asked.text).toContain("Docs isn't built.");
    expect(asked.text).toContain("Rebuild it.");
  });
});

describe("FailureState", () => {
  const FAILED: ShownFailure = {
    message: "The routines couldn't load.",
    details: "HTTP 500\nboom",
    isHelpOwed: true,
  };

  it("shows one sentence, its details, the surface's way out, and the remedies, page-sized by default", () => {
    const { parent, live } = greetedPage({ canReportBug: true });
    const retried: string[] = [];
    m.render(
      root,
      m(FailureState, {
        connection: live,
        failure: FAILED,
        action: { label: "Try again", onclick: () => retried.push("again") },
        extra: "routines-failed",
      }),
    );
    const state = root.querySelector<HTMLElement>(".failure-state.routines-failed")!;
    expect(state.classList.contains("failure-state--inline")).toBe(false);
    expect(state.querySelectorAll("p")).toHaveLength(1);
    expect(state.querySelector(".failure-state-message")?.textContent).toBe(FAILED.message);
    expect(state.querySelector(".see-details pre")?.textContent).toBe("HTTP 500\nboom");
    const buttons = Array.from(state.querySelectorAll("button"));
    expect(buttons.map((button) => button.textContent)).toEqual(["Try again", "Ask an agent to fix this"]);
    buttons[0].click();
    expect(retried).toEqual(["again"]);
    buttons[1].click();
    const [asked] = parent.postMessage.mock.lastCall as [Record<string, unknown>, string];
    expect(asked.type).toBe(SHELL_ASK_AGENT);
  });

  it("offers Report a bug where no agent can be asked, and only its own way out for a failure that owes no help", () => {
    const { live } = greetedPage({ canReportBug: true });
    m.render(root, m(FailureState, { connection: live, failure: FAILED, isAgentWithheld: true, inline: true }));
    expect(root.querySelector(".failure-state--inline")).not.toBeNull();
    expect(drawnIcon(root.querySelector(".report-bug"))).toBe("bug");

    m.render(
      root,
      m(FailureState, {
        connection: live,
        failure: { message: "The workspace didn't answer.", details: null, isHelpOwed: false },
        action: { label: "Try again", onclick: () => undefined },
      }),
    );
    expect(Array.from(root.querySelectorAll("button")).map((button) => button.textContent)).toEqual(["Try again"]);
    expect(root.querySelector(".see-details")).toBeNull();
  });

  it("reads on the inverse surface with onInverse: the sentence and the details take its colours", () => {
    const { live } = greetedPage();
    const view = (onInverse: boolean): m.Children =>
      m(FailureState, {
        connection: live,
        failure: FAILED,
        action: { label: "Try again", onclick: () => undefined },
        onInverse,
      });
    m.render(root, view(true));
    expect(root.querySelector(".failure-state-message")?.className).toContain("text-content-inverse");
    expect(root.querySelector(".see-details-toggle")?.className).toContain("text-content-inverse-subtle");
    expect(root.querySelector(".see-details-text")?.className).not.toContain("bg-surface-sunken");

    m.render(root, view(false));
    expect(root.querySelector(".failure-state-message")?.className).toContain("text-content-subtle");
    expect(root.querySelector(".see-details-text")?.className).toContain("bg-surface-sunken");
  });

  it("makes its first button primary and the rest secondary, the way out leading, in the dark pair with onInverse", () => {
    const { live } = greetedPage({ canReportBug: true });
    const retry = { label: "Try again", onclick: () => undefined };
    const variants = (attrs: Partial<m.Attributes>): (string | null)[] => {
      m.render(root, m(FailureState, { connection: live, failure: FAILED, ...attrs }));
      return Array.from(root.querySelectorAll("button"), (button) => button.getAttribute("data-variant"));
    };
    expect(variants({ action: retry })).toEqual(["primary", "secondary"]);
    expect(variants({})).toEqual(["primary"]);
    expect(variants({ action: retry, isAgentWithheld: true, inline: true })).toEqual(["primary", "secondary"]);
    expect(variants({ action: retry, onInverse: true })).toEqual(["primary-inverse", "secondary-inverse"]);
    expect(variants({ onInverse: true })).toEqual(["primary-inverse"]);
  });

  it("draws further ways out after the lead one and before the remedies, in one row, only the first primary", () => {
    const { live } = greetedPage();
    const pressed: string[] = [];
    const wayOut = (label: string) => ({ label, onclick: () => pressed.push(label) });
    const row = (attrs: Partial<m.Attributes>): (string | null)[][] => {
      m.render(root, m(FailureState, { connection: live, failure: FAILED, ...attrs }));
      expect(root.querySelectorAll(".failure-state-actions")).toHaveLength(1);
      return Array.from(root.querySelectorAll("button"), (button) => [
        button.textContent,
        button.getAttribute("data-variant"),
      ]);
    };
    expect(row({ action: wayOut("Try again"), moreActions: [wayOut("Switch provider"), wayOut("Remove")] })).toEqual([
      ["Try again", "primary"],
      ["Switch provider", "secondary"],
      ["Remove", "secondary"],
      ["Ask an agent to fix this", "secondary"],
    ]);
    root.querySelectorAll("button")[1].click();
    expect(pressed).toEqual(["Switch provider"]);
    expect(row({ moreActions: [wayOut("Switch provider")], onInverse: true })).toEqual([
      ["Switch provider", "primary-inverse"],
      ["Ask an agent to fix this", "secondary-inverse"],
    ]);
  });
});
