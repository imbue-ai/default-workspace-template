import { afterEach, describe, expect, it, vi, beforeEach } from "vitest";
import type { QueuedMessage } from "../models/Chats";
import { setParticipantsForTesting } from "../models/Participants";
import { ownerAndVisitorRosterFixture } from "../models/participantFixture";

// vi.mock factories are hoisted, so shared state comes from vi.hoisted. Mithril
// itself is NOT mocked (its hyperscript builds the vnodes these tests inspect).
const mocks = vi.hoisted(() => {
  // Mithril's redraw schedules through requestAnimationFrame; polyfill it so the
  // view's m.redraw() calls don't throw in the node test environment.
  globalThis.requestAnimationFrame ??= ((cb: FrameRequestCallback): number =>
    setTimeout(() => cb(0), 0) as unknown as number) as typeof globalThis.requestAnimationFrame;
  return {
    queued: [] as QueuedMessage[],
    // The backend-reported shoulder-tap availability -- the ONLY thing that decides the
    // button's enabled state (besides the local double-fire guard). Default true.
    available: true,
    shoulderTap: vi.fn(async () => ({ status: "tapped" })),
  };
});

vi.mock("../models/Chats", () => ({
  addHeldSendFailedListener: () => undefined,
  getQueuedMessagesForChat: () => mocks.queued,
  getShoulderTapAvailableForChat: () => mocks.available,
}));
vi.mock("../models/Response", () => ({
  shoulderTap: mocks.shoulderTap,
}));
vi.mock("@imbue/workspace-ui/src/models/request-error", () => ({ describeRequestError: (e: unknown) => String(e) }));

import { buildMessageWithAttachments } from "../models/attachments";
import { renderQueuedMessages } from "./QueuedMessageView";
import { OTHER_BUBBLE_CLASS, OTHER_BUBBLE_CONTINUED_CLASS, USER_BUBBLE_CONTINUED_CLASS } from "./user-message-display";

type AnyVnode = { tag?: unknown; attrs?: Record<string, unknown>; children?: unknown; text?: unknown };

function flatten(node: unknown): AnyVnode[] {
  if (node === null || node === undefined || typeof node !== "object") {
    return [];
  }
  if (Array.isArray(node)) {
    return node.flatMap(flatten);
  }
  const vnode = node as AnyVnode;
  // A closure-component vnode (e.g. m(Button, ...)) carries no markup of its
  // own -- its view runs only when mithril renders it -- so expand it and
  // flatten what it renders.
  if (typeof vnode.tag === "function") {
    const component = (vnode.tag as (v: AnyVnode) => { view: (v: AnyVnode) => unknown })(vnode);
    return flatten(component.view(vnode));
  }
  return [vnode, ...flatten(vnode.children)];
}

function renderedText(node: unknown): string {
  return flatten(node)
    .map((vnode) =>
      typeof vnode.text === "string" ? vnode.text : typeof vnode.children === "string" ? vnode.children : "",
    )
    .join(" ");
}

function findByClass(node: unknown, className: string): AnyVnode | undefined {
  return flatten(node).find((vnode) => {
    const attrs = vnode.attrs ?? {};
    return [attrs.class, attrs.className].some((v) => typeof v === "string" && v.includes(className));
  });
}

/** The first vnode wearing exactly the class `className`, which a substring search would confuse with a longer
 *  class that starts the same way (`message-author` against the picture's `message-author-picture`). */
function findByExactClass(node: unknown, className: string): AnyVnode | undefined {
  return flatten(node).find((vnode) => {
    const attrs = vnode.attrs ?? {};
    return [attrs.class, attrs.className].some((v) => typeof v === "string" && v.split(/\s+/).includes(className));
  });
}

function allByClass(node: unknown, className: string): AnyVnode[] {
  return flatten(node).filter((vnode) => {
    const attrs = vnode.attrs ?? {};
    return [attrs.class, attrs.className].some((v) => typeof v === "string" && v.includes(className));
  });
}

function queuedMessage(queued_id: string, content: string, is_sending = false): QueuedMessage {
  return { queued_id, content, timestamp: "2026-08-07T00:00:00.000Z", is_sending };
}

describe("renderQueuedMessages", () => {
  beforeEach(() => {
    mocks.queued = [];
    mocks.available = true;
    mocks.shoulderTap.mockClear();
  });

  it("renders nothing when the queue is empty", () => {
    expect(renderQueuedMessages("agent-1")).toEqual([]);
  });

  it("renders a header row with the label and the shoulder-tap button plus one bubble per message", () => {
    mocks.queued = [queuedMessage("q1", "first"), queuedMessage("q2", "second")];
    const nodes = renderQueuedMessages("agent-1");
    expect(nodes).toHaveLength(1);
    const text = renderedText(nodes);
    // Header label on the left, shoulder-tap on the right; NO interrupt button.
    expect(text).toContain("Queued messages");
    expect(text).toContain("Shoulder tap");
    expect(text).not.toContain("Interrupt");
    // Both queued messages render verbatim, one bubble each.
    expect(text).toContain("first");
    expect(text).toContain("second");
    expect(allByClass(nodes, "queued-message")).toHaveLength(2);
  });

  it("draws a queued message's attachment as markdown, without the label it carries to the agent", () => {
    const path = "/code/uploads/abc/photo.png";
    mocks.queued = [queuedMessage("q1", buildMessageWithAttachments("look at this", [path]))];

    const bubble = findByClass(renderQueuedMessages("agent-1"), USER_BUBBLE_CONTINUED_CLASS);

    expect(renderedText(bubble)).toContain("look at this");
    expect(renderedText(bubble)).not.toContain("See attachment here:");
    const markdownContents = flatten(bubble).flatMap((vnode) =>
      typeof vnode.attrs?.content === "string" ? [vnode.attrs.content] : [],
    );
    expect(markdownContents).toEqual([`![${path}](${path})`]);
  });

  it("shows a queued background-task report as its one-line notice, not the raw report", () => {
    const report =
      "<background-task-report>\n<summary>Wait for the worker (finished)</summary>\nExit code: 0\n</background-task-report>";
    mocks.queued = [
      {
        ...queuedMessage("q1", report),
        display: "notice",
        display_label: "Background task",
        display_body: "Wait for the worker (finished)",
      },
      { ...queuedMessage("q2", "my own words"), display: null, display_label: null, display_body: null },
    ];

    const nodes = renderQueuedMessages("agent-1");

    const notice = findByClass(nodes, "queued-notice");
    expect(renderedText(notice)).toContain("Background task:");
    expect(renderedText(notice)).toContain("Wait for the worker (finished)");
    expect(renderedText(nodes)).not.toContain("<background-task-report>");
    // The user's own queued message is still a verbatim bubble beside it.
    expect(renderedText(findByClass(nodes, USER_BUBBLE_CONTINUED_CLASS))).toContain("my own words");
  });

  it("never draws a queued request verdict as a bubble, and shows no queue for verdicts alone", () => {
    const grant =
      "Your cross-workspace permission request was granted (List and read workspaces) for all workspaces. " +
      "(resolution: granted, request_id: 03bf6adc890a41f88b57b8d65cbf89ae)";
    const stored = "Secret stored: data/.secrets/app.env (APP_TOKEN) (secret: stored, request_id: 7f3c2a)";
    const verdicts: QueuedMessage[] = [
      { ...queuedMessage("q1", grant), display: "permission_resolution" },
      { ...queuedMessage("q2", stored), display: "secret_resolution" },
    ];

    mocks.queued = verdicts;
    const verdictsAlone = renderQueuedMessages("agent-1");
    mocks.queued = [...verdicts, queuedMessage("q3", "my own words")];
    const besideWords = renderQueuedMessages("agent-1");

    expect(verdictsAlone).toEqual([]);
    expect(renderedText(besideWords)).not.toContain("request was granted");
    expect(renderedText(besideWords)).not.toContain("Secret stored");
    expect(allByClass(besideWords, "queued-message")).toHaveLength(1);
    expect(renderedText(findByClass(besideWords, USER_BUBBLE_CONTINUED_CLASS))).toContain("my own words");
  });

  it("draws a report the backend is sending like the transcript notice it becomes, and a parked one muted", () => {
    const report =
      "<background-task-report>\n<summary>Wait for the worker (finished)</summary>\nExit code: 0\n</background-task-report>";
    const reportEntry = (queued_id: string, is_sending: boolean): QueuedMessage => ({
      ...queuedMessage(queued_id, report, is_sending),
      display: "notice",
      display_label: "Background task",
      display_body: "Wait for the worker (finished)",
    });

    mocks.queued = [reportEntry("q1", true)];
    const sendingClass = String(findByClass(renderQueuedMessages("agent-1"), "queued-notice")?.attrs?.className);
    expect(sendingClass).not.toContain("opacity-dimmed");
    expect(sendingClass).toContain("mb-2");

    mocks.queued = [reportEntry("q1", false), queuedMessage("q2", "boop")];
    const parkedClass = String(findByClass(renderQueuedMessages("agent-1"), "queued-notice")?.attrs?.className);
    expect(parkedClass).toContain("opacity-dimmed");
    expect(parkedClass).not.toContain("mb-2");
  });

  it("gives the shoulder-tap button the exact hover tooltip text", () => {
    mocks.queued = [queuedMessage("q1", "hi")];
    const button = findByClass(renderQueuedMessages("agent-1"), "queued-action--flush");
    expect(button?.attrs?.["aria-label"]).toBe("Gently interrupt your agent to send queued messages early");
  });

  it("shows an info affordance next to the label with the explanatory tooltip", () => {
    mocks.queued = [queuedMessage("q1", "hi")];
    const info = findByClass(renderQueuedMessages("agent-info"), "queued-info");
    expect(info?.attrs?.["aria-label"]).toBe(
      "Messages below are sent when your agent takes a breather mid-work or finishes a turn.",
    );
  });

  it("fires the one harness-agnostic shoulder-tap intent on click (no harness branch)", async () => {
    mocks.queued = [queuedMessage("q1", "hi")];
    const button = findByClass(renderQueuedMessages("agent-tap"), "queued-action--flush");
    await (button?.attrs?.onclick as () => Promise<void>)();
    expect(mocks.shoulderTap).toHaveBeenCalledWith("agent-tap");
  });

  it("renders the live backend snapshot during a tap -- no local freeze or reconstruction", async () => {
    const agent = "agent-live-snapshot";
    mocks.queued = [queuedMessage("q1", "hi")];
    let resolveTap: () => void = () => {};
    mocks.shoulderTap.mockImplementationOnce(
      () => new Promise<{ status: string }>((resolve) => (resolveTap = () => resolve({ status: "tapped" }))),
    );

    const button = findByClass(renderQueuedMessages(agent), "queued-action--flush");
    const pending = (button?.attrs?.onclick as () => Promise<void>)();

    // No frozen group is ever painted; the frontend mirrors the backend snapshot.
    expect(findByClass(renderQueuedMessages(agent), "queued-group--frozen")).toBeUndefined();
    // When the backend snapshot empties, the group empties with it -- nothing held back.
    mocks.queued = [];
    expect(renderQueuedMessages(agent)).toEqual([]);

    resolveTap();
    await pending;
    expect(mocks.shoulderTap).toHaveBeenCalledWith(agent);
  });

  it("greys the button when the backend reports the tap unavailable", () => {
    // A non-empty queue still renders the group, but availability=false greys the button --
    // the frontend computes nothing, it just obeys the backend flag.
    mocks.queued = [queuedMessage("q1", "hi")];
    mocks.available = false;
    const button = findByClass(renderQueuedMessages("agent-unavail"), "queued-action--flush");
    expect(button?.attrs?.["aria-disabled"]).toBe("true");
    // aria-disabled, never disabled: a disabled button suppresses the hover/focus events
    // the explanatory tooltip needs, and it matters most exactly while greyed.
    expect(button?.attrs?.disabled).toBeUndefined();
  });

  it("ignores clicks while the backend reports the tap unavailable", async () => {
    // aria-disabled does not block DOM clicks, so the click-time guard must.
    mocks.queued = [queuedMessage("q1", "hi")];
    mocks.available = false;
    const button = findByClass(renderQueuedMessages("agent-unavail"), "queued-action--flush");
    await (button?.attrs?.onclick as () => Promise<void>)();
    expect(mocks.shoulderTap).not.toHaveBeenCalled();
  });

  it("greys the button while this tap's own request is in flight, then re-enables it", async () => {
    const agent = "agent-inflight-tap";
    mocks.queued = [queuedMessage("q1", "hi")];
    mocks.available = true;
    // Available and nothing in flight -> the button is live, no greying attr at all.
    expect(findByClass(renderQueuedMessages(agent), "queued-action--flush")?.attrs?.["aria-disabled"]).toBeUndefined();

    let resolveTap: () => void = () => {};
    mocks.shoulderTap.mockImplementationOnce(
      () => new Promise<{ status: string }>((resolve) => (resolveTap = () => resolve({ status: "tapped" }))),
    );
    const button = findByClass(renderQueuedMessages(agent), "queued-action--flush");
    const pending = (button?.attrs?.onclick as () => Promise<void>)();

    // The tap is running -> the button greys so it cannot double-fire.
    expect(findByClass(renderQueuedMessages(agent), "queued-action--flush")?.attrs?.["aria-disabled"]).toBe("true");

    resolveTap();
    await pending;
    // Settled -> the button is live again.
    expect(findByClass(renderQueuedMessages(agent), "queued-action--flush")?.attrs?.["aria-disabled"]).toBeUndefined();
  });

  // A published entry is not necessarily a PARKED one. The backend flags an entry it is about
  // to type, or is typing, as ``is_sending`` -- agy's send to an idle agent, codex's
  // shoulder-tap resend. Those bubbles already render as ordinary sends; the group chrome
  // around them was the only thing still claiming they were queued.
  it("renders no queued-group chrome when every entry is sending", () => {
    mocks.queued = [queuedMessage("q1", "beep", true)];

    const rendered = renderQueuedMessages("agent-1");

    expect(findByClass(rendered, "queued-header")).toBeUndefined();
    expect(findByClass(rendered, "queued-action--flush")).toBeUndefined();
    expect(findByClass(rendered, "queued-group")).toBeUndefined();
    expect(renderedText(rendered)).not.toContain("Queued messages");
    // Still visible, drawn as an ordinary send -- suppressing the chrome must not suppress the
    // message (contract A1a).
    expect(renderedText(rendered)).toContain("beep");
    expect(findByClass(rendered, "outgoing-message--sending")).toBeDefined();
    expect(renderedText(rendered)).not.toContain("Sending");
    // Bare, it stands apart like the optimistic bubble it replaces.
    expect(String(findByClass(rendered, "outgoing-message--sending")?.attrs?.className)).toContain("mb-5");
  });

  it("still shows the chrome when only some entries are sending", () => {
    mocks.queued = [queuedMessage("q1", "beep", true), queuedMessage("q2", "boop")];

    const rendered = renderQueuedMessages("agent-1");

    expect(findByClass(rendered, "queued-header")).toBeDefined();
    expect(findByClass(rendered, "queued-action--flush")).toBeDefined();
    expect(renderedText(rendered)).toContain("Queued messages");
    // Inside the group the group's own gap spaces the bubbles, the sending one included.
    expect(String(findByClass(rendered, "outgoing-message--sending")?.attrs?.className)).not.toContain("mb-5");
  });
});

describe("renderQueuedMessages in a shared workspace", () => {
  const roster = ownerAndVisitorRosterFixture();
  // A visitor's message is queued as the agent was handed it; the backend joins its sender and decides its body.
  const glennsMessage = (queued_id: string, is_sending: boolean): QueuedMessage => ({
    ...queuedMessage(queued_id, "[from: glenn] hi", is_sending),
    display: "prompt_with_context",
    display_body: "hi",
    author: "user:glenn-2",
    author_name: "glenn",
  });

  beforeEach(() => {
    mocks.queued = [];
    mocks.available = true;
  });

  afterEach(() => {
    setParticipantsForTesting(null, []);
  });

  it("names another person once over a run of their queued messages, in their words alone, and the viewer never", () => {
    setParticipantsForTesting("user:owner-1", roster);
    mocks.queued = [glennsMessage("q1", false), glennsMessage("q2", false), queuedMessage("q3", "and mine")];

    const rendered = renderQueuedMessages("agent-1");

    const [glennsFirst, glennsSecond, owners] = allByClass(rendered, "queued-message");
    expect(String(glennsFirst?.attrs?.className)).toContain("message-other");
    expect(renderedText(findByExactClass(glennsFirst, "message-author")).trim()).toBe("Glenn");
    expect(renderedText(findByClass(glennsFirst, OTHER_BUBBLE_CLASS)).trim()).toBe("hi");
    expect(renderedText(rendered)).not.toContain("[from:");
    // Further down Glenn's run: the bubble alone, as his second turn would be.
    expect(String(glennsSecond?.attrs?.className)).toContain("message-other");
    expect(findByExactClass(glennsSecond, "message-author")).toBeUndefined();
    expect(findByClass(glennsSecond, "message-user-bubble")?.attrs?.className).toBe(
      `${OTHER_BUBBLE_CONTINUED_CLASS} opacity-dimmed`,
    );
    // The group's header names the viewer's own, so it wears no "You" even after another person's run.
    expect(String(owners?.attrs?.className)).not.toContain("message-other");
    expect(findByExactClass(owners, "message-you")).toBeUndefined();
    expect(renderedText(findByClass(owners, USER_BUBBLE_CONTINUED_CLASS)).trim()).toBe("and mine");
  });

  it("draws the sender's own queued message as theirs, and one being sent under its sender too", () => {
    setParticipantsForTesting("user:glenn-2", roster);
    mocks.queued = [glennsMessage("q1", false)];
    const own = renderQueuedMessages("agent-1");
    expect(findByExactClass(own, "message-author")).toBeUndefined();
    expect(renderedText(findByClass(own, USER_BUBBLE_CONTINUED_CLASS)).trim()).toBe("hi");

    setParticipantsForTesting("user:owner-1", roster);
    mocks.queued = [glennsMessage("q1", true)];
    const sending = renderQueuedMessages("agent-1");
    expect(String(findByClass(sending, "outgoing-message--sending")?.attrs?.className)).toContain("message-other");
    expect(renderedText(findByExactClass(sending, "message-author")).trim()).toBe("Glenn");
    expect(renderedText(sending)).not.toContain("[from:");
  });
});
