// @vitest-environment jsdom
/**
 * The agent-terminal pane's liveness gate: a positively-dead agent gets the stopped
 * face instead of a mounted ttyd iframe (which would reconnect-loop against the missing
 * tmux session), UNKNOWN keeps the iframe (non-evidence is not death), and a start the pane ran on its own that
 * FAILS while the agent stays dead says so on the stopped face, as the shared in-page failure state; a press of
 * Start agent that fails is told over the composer, where a failed action in a chat goes. An agent the chat already
 * reports alive skips the start, so opening its terminal never claims to start an agent that is running.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RetryMeans } from "@imbue/workspace-ui/src/models/failure";

vi.hoisted(() => {
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
});

const agentState: { agent: ChatSnapshot | null } = { agent: null };
vi.mock("../models/Chats", () => ({ getChatById: () => agentState.agent }));
vi.mock("../models/HarnessCatalog", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/HarnessCatalog")>()),
  getHarnessCatalog: (await import("../models/harnessCatalogFixture")).harnessCatalogFixture,
}));

const raisedNotices = vi.hoisted(
  () =>
    [] as {
      chatId: string;
      notice: { describe: (error: unknown, retry: RetryMeans) => { body: (string | null)[] }; error: unknown };
    }[],
);
vi.mock("./MessageInput", () => ({
  raiseFailureNotice: (chatId: string, notice: (typeof raisedNotices)[number]["notice"]) =>
    raisedNotices.push({ chatId, notice }),
}));

// The stub just marks where the terminal iframe would mount.
vi.mock("./TerminalFrame", () => ({
  TerminalFrame: {
    view: () => m("div", { class: "iframe-panel-stub" }),
  },
}));

import m from "mithril";

import type { ChatSnapshot } from "../models/Chats";
import { chatSnapshotFixture, handoffStateFixture } from "../models/chatSnapshotFixture";
import { AgentTerminalPanel } from "./AgentTerminalPanel";
import { framePageInShell } from "../shellConnectionFixture";

const ATTRS = { chatId: "agent-1", url: "http://localhost/terminal/", title: "terminal" };

function mountPanel(): HTMLElement {
  const root = document.createElement("div");
  document.body.appendChild(root);
  m.mount(root, { view: () => m(AgentTerminalPanel, ATTRS) });
  return root;
}

async function settle(): Promise<void> {
  // Let the start fetch resolve and the scheduled redraw (a rAF -> setTimeout here) run.
  await new Promise((resolve) => setTimeout(resolve, 5));
  m.redraw.sync();
}

describe("the agent terminal's liveness gate", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    agentState.agent = null;
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, text: async () => "{}", json: async () => ({}) })),
    );
  });

  it("unmounts the iframe for a positively-dead agent and offers a Start button", async () => {
    agentState.agent = chatSnapshotFixture("agent-1", {
      name: "sunny-hollow",
      active_agent: { name: "sunny-hollow", state: "STOPPED" },
    });
    const root = mountPanel();
    await settle();
    expect(root.querySelector(".agent-terminal-stopped")).not.toBeNull();
    expect(root.querySelector(".iframe-panel-stub")).toBeNull();
    expect(root.querySelector(".agent-terminal-start")).not.toBeNull();
    expect(root.textContent).toContain("sunny-hollow");
  });

  it("reports the switch's phase under the chat's name, with no Start, while a dead agent converges", async () => {
    agentState.agent = chatSnapshotFixture("agent-1", {
      name: "Chat-8",
      handoff: handoffStateFixture({ phase: "switching" }),
      active_agent: { name: "archived-1-Chat-8-agent-1", state: "STOPPED" },
    });
    const root = mountPanel();
    await settle();
    expect(root.querySelector(".iframe-panel-stub")).toBeNull();
    expect(root.querySelector(".agent-terminal-start")).toBeNull();
    expect(root.textContent).toContain("Chat-8");
    expect(root.textContent).not.toContain("archived-1-Chat-8-agent-1");
    expect(root.textContent).toContain("Starting Codex…");
  });

  it("keeps the iframe for a live agent and for UNKNOWN (non-evidence is not death)", async () => {
    for (const state of ["RUNNING", "UNKNOWN"]) {
      document.body.innerHTML = "";
      agentState.agent = chatSnapshotFixture("agent-1", { active_agent: { name: "sunny-hollow", state } });
      const root = mountPanel();
      await settle();
      expect(root.querySelector(".iframe-panel-stub"), state).not.toBeNull();
      expect(root.querySelector(".agent-terminal-stopped"), state).toBeNull();
    }
  });

  it("mounts the iframe at once for a running agent, with no start and no starting line", () => {
    agentState.agent = chatSnapshotFixture("agent-1", { active_agent: { name: "sunny-hollow", state: "WAITING" } });
    const root = mountPanel();
    expect(root.querySelector(".iframe-panel-stub")).not.toBeNull();
    expect(root.querySelector(".agent-terminal-starting")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("says the agent is starting while a stopped agent's start runs, then mounts the iframe", async () => {
    agentState.agent = chatSnapshotFixture("agent-1", { active_agent: { name: "sunny-hollow", state: "STOPPED" } });
    let resolveStart: (value: unknown) => void = () => {};
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise((resolve) => (resolveStart = resolve))),
    );
    const root = mountPanel();
    expect(root.querySelector(".agent-terminal-starting")?.textContent).toBe("Starting the agent...");
    expect(root.querySelector(".iframe-panel-stub")).toBeNull();

    agentState.agent = chatSnapshotFixture("agent-1", { active_agent: { name: "sunny-hollow", state: "RUNNING" } });
    resolveStart({ ok: true, status: 200, json: async () => ({}) });
    await settle();
    expect(root.querySelector(".agent-terminal-starting")).toBeNull();
    expect(root.querySelector(".iframe-panel-stub")).not.toBeNull();
  });

  it("surfaces a failed start on the stopped face instead of failing silently", async () => {
    agentState.agent = chatSnapshotFixture("agent-1", { active_agent: { name: "sunny-hollow", state: "STOPPED" } });
    const body = JSON.stringify({ detail: "Failed to start agent 'sunny-hollow': no such agent" });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: false, status: 500, text: async () => body, json: async () => JSON.parse(body) })),
    );
    const shell = framePageInShell(true);
    const root = mountPanel();
    await settle();

    // The auto-start on open already failed; the face says so in the shared failure state, in a sentence of ours,
    // with the server's words behind See details.
    const sentence = "The agent couldn't be started.";
    expect(root.querySelector(".agent-terminal-stopped .failure-state")).not.toBeNull();
    expect(root.querySelector(".failure-state-message")?.textContent).toBe(sentence);
    expect(root.querySelector(".see-details-text")?.textContent).toContain("no such agent");
    // An agent is offered, in place of a bug report, and is asked about the failure as the face words it.
    expect(root.querySelector(".report-bug")).toBeNull();
    (root.querySelector(".ask-agent-to-fix") as HTMLElement).click();
    const [ask] = shell.posted("shell:ask-agent");
    expect(String(ask?.text)).toMatch(new RegExp(`^Imbue Studio showed the user this failure: ${sentence}`));
    expect(String(ask?.text)).toContain("no such agent");
    shell.release();

    // Its Try again that fails again keeps the state, not silently resetting.
    (root.querySelector(".failure-state-action") as HTMLElement).click();
    await settle();
    expect(root.querySelector(".failure-state-message")?.textContent).toBe(sentence);
    expect(raisedNotices).toEqual([]);
  });
});

describe("the agent terminal's Start agent button", () => {
  it("tells a refused start over the composer, not on the face", async () => {
    raisedNotices.length = 0;
    document.body.innerHTML = "";
    agentState.agent = chatSnapshotFixture("agent-1", { active_agent: { name: "sunny-hollow", state: "STOPPED" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: true, status: 200, text: async () => "{}", json: async () => ({}) })),
    );
    const root = mountPanel();
    await settle();
    const body = JSON.stringify({ detail: "Failed to start agent 'sunny-hollow': no such agent" });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({ ok: false, status: 500, text: async () => body, json: async () => JSON.parse(body) })),
    );

    (root.querySelector(".agent-terminal-start") as HTMLElement).click();
    await settle();

    expect(root.querySelector(".failure-state")).toBeNull();
    expect(raisedNotices.map(({ chatId }) => chatId)).toEqual(["agent-1"]);
    const [{ notice }] = raisedNotices;
    expect(notice.describe(notice.error, "button").body).toEqual(["The agent couldn't be started."]);
  });
});
