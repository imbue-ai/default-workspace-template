// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import m from "mithril";
import { buildMessageWithAttachments } from "../models/attachments";
import { DICTATION_NOTE, withDictationNote } from "../models/dictationNote";
import { setParticipantsForTesting, type Participant } from "../models/Participants";
import { personFixture } from "../models/participantFixture";
import type { UserMessageEvent } from "../models/Response";
import { authorOfTurn, copyableUserText, renderUserMessage, StableUserMessage } from "./user-message-display";

function collectClasses(node: unknown): string[] {
  if (node == null) return [];
  if (Array.isArray(node)) return node.flatMap(collectClasses);
  if (typeof node === "object") {
    const v = node as { attrs?: { className?: unknown }; children?: unknown };
    const own = typeof v.attrs?.className === "string" ? [v.attrs.className] : [];
    return [...own, ...collectClasses(v.children)];
  }
  return [];
}

function allText(node: unknown): string {
  if (node == null) return "";
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(allText).join("");
  if (typeof node === "object") {
    const v = node as { tag?: unknown; text?: unknown; children?: unknown };
    // A trusted-HTML vnode (an icon's svg) holds markup, not words the bubble shows.
    if (v.tag === "<") return "";
    const own = typeof v.text === "string" ? v.text : "";
    return own + allText(v.children);
  }
  return "";
}

/** What each `MarkdownContent` in the tree was handed; the bubble delegates its attachment
 *  block to one, which renders as innerHTML and so has no text of its own to collect. */
function markdownContents(node: unknown): string[] {
  if (node == null) return [];
  if (Array.isArray(node)) return node.flatMap(markdownContents);
  if (typeof node === "object") {
    const v = node as { attrs?: { content?: unknown }; children?: unknown };
    const own = typeof v.attrs?.content === "string" ? [v.attrs.content] : [];
    return [...own, ...markdownContents(v.children)];
  }
  return [];
}

function renderInner(event: UserMessageEvent): m.Children {
  const comp = StableUserMessage();
  return comp.view(m(StableUserMessage, { event })) as m.Children;
}

/** The bubble a person's turn draws, without the name over it. */
function renderBubble(event: UserMessageEvent): m.Vnode | undefined {
  const inner = renderInner(event);
  return (Array.isArray(inner) ? inner : [inner]).find(
    (node): node is m.Vnode =>
      typeof node === "object" &&
      node !== null &&
      String((node as m.Vnode<{ className?: string }>).attrs?.className ?? "").includes("message-user-bubble"),
  );
}

describe("user-message-display system chips", () => {
  it("draws a system chip without the tool-call part: it is not a tool the agent called", () => {
    const event: UserMessageEvent = {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-stop-hook",
      source: "claude",
      role: "user",
      content: "Stop hook feedback:\nlint failed",
      display: "chip",
      display_label: "Stop hook feedback",
    };
    const root = document.createElement("div");
    m.render(root, renderInner(event));

    expect(root.textContent).toContain("Stop hook feedback");
    expect(root.querySelector('[data-part="chat.tool-call"]')).toBeNull();
  });
});

describe("user-message-display status messages", () => {
  // A compaction renders as chips in the agent's chip rows (compaction-chips.ts), which the
  // transcript walk places; it has no row of its own here.
  it("renders no row for a compaction, with or without a summary", () => {
    const event: UserMessageEvent = {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-status-summary",
      source: "claude",
      role: "system",
      content: "Context was compacted",
      display: "status",
      non_turn_tail: true,
      compaction_cause: "idle",
    };
    expect(renderUserMessage(event)).toBeNull();
    expect(renderUserMessage({ ...event, display_body: "Summary of earlier conversation." })).toBeNull();
  });

  it("renders a typed /compact as the user's own bubble", () => {
    const event: UserMessageEvent = {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-compact-command",
      source: "claude",
      role: "user",
      content: "/compact",
      non_turn_tail: true,
    };
    expect(collectClasses(renderUserMessage(event))).toContain("message message-user flex flex-col items-end mb-5");
    expect(allText(renderBubble(event))).toBe("/compact");
  });
});

describe("user-message-display prompt bubbles", () => {
  const SEED_BLOCK = "<chat-seed-context>\nthe conversation the chat opened on\n</chat-seed-context>";
  const ATTACHMENT_MARKDOWN = "![/code/uploads/aaa/diagram.png](/code/uploads/aaa/diagram.png)";
  const ATTACHMENT = `See attachment here: ${ATTACHMENT_MARKDOWN}`;

  function wrappedSend(spoken: string): UserMessageEvent {
    return {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-seeded-first-send",
      source: "claude",
      role: "user",
      content: `${SEED_BLOCK}\n${spoken}`,
      display: "prompt_with_context",
      display_body: spoken,
    };
  }

  it("shows only what the user typed when the chat app wrapped the send in context", () => {
    const inner = renderBubble(wrappedSend("1"));

    expect(allText(inner)).toBe("1");
    expect(allText(inner)).not.toContain("chat-seed-context");
  });

  it("still renders the attachment a wrapped send carries, beside the words", () => {
    const inner = renderBubble(wrappedSend(`here you go\n\n${ATTACHMENT}`));

    expect(allText(inner)).toBe("here you go");
    expect(markdownContents(inner)).toEqual([ATTACHMENT_MARKDOWN]);
  });
});

describe("user-message-display dictated messages", () => {
  const IMAGE_PATH = "/code/uploads/aaa/diagram.png";
  const ATTACHMENT_MARKDOWN = `![${IMAGE_PATH}](${IMAGE_PATH})`;

  function sentMessage(content: string): UserMessageEvent {
    return {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-dictated",
      source: "claude",
      role: "user",
      content,
    };
  }

  it("shows only the words of a message sent with a dictation note", () => {
    const inner = renderBubble(sentMessage(withDictationNote("rename the parser module")));

    expect(allText(inner)).toBe("rename the parser module");
    expect(markdownContents(inner)).toEqual([]);
  });

  it("shows the words and still renders the attachment of a dictated message that carries one", () => {
    const content = buildMessageWithAttachments(withDictationNote("here you go"), [IMAGE_PATH]);

    const inner = renderBubble(sentMessage(content));

    expect(allText(inner)).toBe("here you go");
    expect(markdownContents(inner)).toEqual([ATTACHMENT_MARKDOWN]);
  });

  it("shows only the words of a dictated message the chat app wrapped in context", () => {
    const spoken = buildMessageWithAttachments(withDictationNote("here you go"), [IMAGE_PATH]);
    const event: UserMessageEvent = {
      ...sentMessage(`[from: Bob] ${spoken}`),
      display: "prompt_with_context",
      display_body: spoken,
    };

    const inner = renderBubble(event);

    expect(allText(inner)).toBe("here you go");
    expect(markdownContents(inner)).toEqual([ATTACHMENT_MARKDOWN]);
  });

  it("still renders an attachment the words themselves name when the note comes after it", () => {
    // A message handed back to the composer returns as text, attachment block and all, and is sent again from there.
    const resent = withDictationNote(buildMessageWithAttachments("here you go", [IMAGE_PATH]));

    const inner = renderBubble(sentMessage(resent));

    expect(allText(inner)).toBe("here you go");
    expect(markdownContents(inner)).toEqual([ATTACHMENT_MARKDOWN]);
  });

  it("draws the attachment alone for a message that is only a note and an attachment", () => {
    const inner = renderBubble(sentMessage(buildMessageWithAttachments(DICTATION_NOTE, [IMAGE_PATH])));

    expect(allText(inner)).toBe("");
    expect(markdownContents(inner)).toEqual([ATTACHMENT_MARKDOWN]);
  });
});

describe("user-message-display other people's turns", () => {
  function roster(): Participant[] {
    return [
      personFixture("user:owner-1", "Josh", { is_owner: true }),
      personFixture("user:bob-2", "Bob", { profile_picture_url: "https://p.example/bob.png" }),
    ];
  }

  function turn(author: { author: string; author_name: string } | null): UserMessageEvent {
    return {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-turn",
      source: "claude",
      role: "user",
      content: "hello",
      ...(author ?? {}),
    };
  }

  function mounted(event: UserMessageEvent): HTMLElement {
    const root = document.createElement("div");
    m.render(root, renderUserMessage(event));
    return root;
  }

  afterEach(() => {
    setParticipantsForTesting(null, []);
  });

  it("draws every turn as the viewer's own until the page knows who it is", () => {
    expect(collectClasses(renderUserMessage(turn({ author: "user:bob-2", author_name: "Bob" })))).toContain(
      "message message-user flex flex-col items-end mb-5",
    );
  });

  it("draws another person's turn on the left, under their name, beside their picture", () => {
    setParticipantsForTesting("user:owner-1", roster());
    const root = mounted(turn({ author: "user:bob-2", author_name: "Robert" }));

    expect(root.firstElementChild?.className).toBe(
      "message message-user message-other flex flex-col items-start mb-5",
    );
    expect(root.querySelector(".message-author")?.textContent).toBe("Bob");
    expect(root.querySelector("[data-participant-picture] img")?.getAttribute("src")).toBe(
      "https://p.example/bob.png",
    );
    expect(root.querySelector("[data-author]")?.getAttribute("data-author")).toBe("user:bob-2");
  });

  it("draws the viewer's own turn on the right, and an unannotated turn as the owner's", () => {
    setParticipantsForTesting("user:bob-2", roster());

    expect(mounted(turn({ author: "user:bob-2", author_name: "Bob" })).querySelector(".message-author")).toBeNull();
    const ownersTurn = mounted(turn(null));
    expect(ownersTurn.querySelector(".message-author")?.textContent).toBe("Josh");
    expect(ownersTurn.querySelector("[data-participant-picture]")?.textContent).toBe("J");
  });

  it("redraws a turn drawn before the page knew who it was, once the roster lands", () => {
    const root = document.createElement("div");
    const event = turn({ author: "user:bob-2", author_name: "Bob" });
    m.render(root, renderUserMessage(event));
    expect(root.querySelector(".message-author")).toBeNull();

    setParticipantsForTesting("user:owner-1", roster());
    m.render(root, renderUserMessage(event));

    expect(root.firstElementChild?.className).toContain("message-other");
    expect(root.querySelector(".message-author")?.textContent).toBe("Bob");
    expect(root.querySelector("[data-participant-picture] img")?.getAttribute("src")).toBe(
      "https://p.example/bob.png",
    );
  });

  it("redraws a turn whose author the roster names differently once the page reads the roster again", () => {
    // The page read the roster before Bob arrived, when it named him by his id.
    const beforeBobArrived = roster().map((entry) =>
      entry.key === "user:bob-2" ? { ...entry, display_name: "bob-2-account-id" } : entry,
    );
    setParticipantsForTesting("user:owner-1", beforeBobArrived);
    const root = document.createElement("div");
    const event = turn({ author: "user:bob-2", author_name: "Bob" });
    m.render(root, renderUserMessage(event));
    expect(root.querySelector(".message-author")?.textContent).toBe("bob-2-account-id");

    setParticipantsForTesting("user:owner-1", roster());
    m.render(root, renderUserMessage(event));

    expect(root.querySelector(".message-author")?.textContent).toBe("Bob");
  });

  it("folds a turn annotated under the synthetic owner key into the owner, for the owner and for a visitor", () => {
    // Annotated before the workspace was shared, read after: the owner's key of the moment is their account's.
    setParticipantsForTesting("user:owner-1", roster());
    expect(mounted(turn({ author: "owner", author_name: "Owner" })).querySelector(".message-author")).toBeNull();

    setParticipantsForTesting("user:bob-2", roster());
    const seenByVisitor = mounted(turn({ author: "owner", author_name: "Owner" }));
    expect(seenByVisitor.querySelector(".message-author")?.textContent).toBe("Josh");
    expect(seenByVisitor.querySelector("[data-author]")?.getAttribute("data-author")).toBe("user:owner-1");
  });

  it("names a run of one person's turns once, over its first bubble, and starts a new run for someone else", () => {
    setParticipantsForTesting("user:owner-1", roster());
    const bob = (id: string): UserMessageEvent => ({
      ...turn({ author: "user:bob-2", author_name: "Bob" }),
      event_id: id,
    });
    const own = (id: string): UserMessageEvent => ({ ...turn(null), event_id: id });
    const render = (event: UserMessageEvent, previousTurn: UserMessageEvent | null): HTMLElement => {
      const root = document.createElement("div");
      m.render(root, renderUserMessage(event, false, previousTurn));
      return root;
    };

    const bobsSecond = render(bob("b2"), bob("b1"));
    expect(bobsSecond.querySelector(".message-author")).toBeNull();
    expect(bobsSecond.querySelector("[data-participant-picture]")).toBeNull();
    expect(bobsSecond.querySelector(".message-user-bubble")?.className).not.toContain("rounded-tl-[4px]");

    const ownFirst = render(own("o1"), bob("b2"));
    expect(ownFirst.querySelector(".message-you")?.textContent).toBe("You");
    expect(ownFirst.querySelector(".message-user-bubble")?.className).toContain("rounded-br-[4px]");
    const ownSecond = render(own("o2"), own("o1"));
    expect(ownSecond.querySelector(".message-you")).toBeNull();
    expect(ownSecond.querySelector(".message-user-bubble")?.className).not.toContain("rounded-br-[4px]");

    const bobAgain = render(bob("b3"), own("o2"));
    expect(bobAgain.querySelector(".message-author")?.textContent).toBe("Bob");
    expect(bobAgain.querySelector(".message-user-bubble")?.className).toContain("rounded-tl-[4px]");
  });

  it("names an author the roster no longer lists by the name the turn carried", () => {
    setParticipantsForTesting("owner", roster());
    const root = mounted(turn({ author: "name:Someone Else", author_name: "Someone Else" }));

    expect(root.querySelector(".message-author")?.textContent).toBe("Someone Else");
    expect(root.querySelector("[data-participant-picture]")?.textContent).toBe("S");
  });

  it("reads the owner's turns as the viewer's own on an owner page that still calls itself owner", () => {
    // The page loaded before the workspace was shared, so its own key is the synthetic one; the owner's later
    // turns are annotated under their account key, which the roster marks as the owner's.
    setParticipantsForTesting("owner", roster());

    expect(authorOfTurn({ author: "user:owner-1", author_name: "Josh" })).toBeNull();
    expect(authorOfTurn({ author: "owner", author_name: undefined })).toBeNull();
    expect(authorOfTurn({ author: undefined, author_name: undefined })).toBeNull();
    expect(authorOfTurn({ author: "user:bob-2", author_name: "Bob" })).toEqual({ key: "user:bob-2", name: "Bob" });
  });

  it("reads both of the owner's keys as the owner's entry on a visitor's page", () => {
    setParticipantsForTesting("user:bob-2", roster());

    expect(authorOfTurn({ author: "owner", author_name: undefined })).toEqual({ key: "user:owner-1", name: "Josh" });
    expect(authorOfTurn({ author: "user:owner-1", author_name: undefined })).toEqual({
      key: "user:owner-1",
      name: "Josh",
    });
    expect(authorOfTurn({ author: "user:bob-2", author_name: "Bob" })).toBeNull();
  });

  it("reads every turn as the viewer's own until the page knows who it is", () => {
    setParticipantsForTesting(null, roster());

    expect(authorOfTurn({ author: "user:bob-2", author_name: "Bob" })).toBeNull();
  });
});

describe("user-message-display sent-again line", () => {
  const event: UserMessageEvent = {
    timestamp: "2026-01-01T00:00:00Z",
    type: "user_message",
    event_id: "evt-resent",
    source: "claude",
    role: "user",
    content: "did you get this?",
  };

  function renderRow(isResent: boolean): HTMLElement {
    const root = document.createElement("div");
    m.render(root, renderUserMessage(event, isResent));
    return root;
  }

  it("draws no line under a message sent once", () => {
    expect(renderRow(false).querySelector(".message-resent-note")).toBeNull();
  });

  it("draws one collapsed line under the bubble of a message sent again, which its help opens", () => {
    const collapsed = renderRow(true);
    expect(collapsed.querySelector(".message-user-bubble")?.textContent).toBe("did you get this?");
    const note = collapsed.querySelector(".message-resent-note");
    expect(note?.textContent).toBe("Sent again?");
    const help = collapsed.querySelector<HTMLButtonElement>(".message-resent-note-help");
    expect(help?.getAttribute("aria-expanded")).toBe("false");

    help!.click();
    const opened = renderRow(true);
    expect(opened.querySelector(".message-resent-note-help")?.getAttribute("aria-expanded")).toBe("true");
    expect(opened.querySelector(".message-resent-note-text")?.textContent).toBe(
      "Imbue Studio couldn't confirm the agent received this message, so it sent it again. " +
        "If the first copy arrived too, the agent may see it twice.",
    );

    opened.querySelector<HTMLButtonElement>(".message-resent-note-help")!.click();
    expect(renderRow(true).querySelector(".message-resent-note-text")).toBeNull();
  });
});

describe("user-message-display copy button", () => {
  const IMAGE_PATH = "/code/uploads/aaa/diagram.png";
  const ATTACHMENT_MARKDOWN = `![${IMAGE_PATH}](${IMAGE_PATH})`;

  function sent(content: string, author: { author: string; author_name: string } | null = null): UserMessageEvent {
    return {
      timestamp: "2026-01-01T00:00:00Z",
      type: "user_message",
      event_id: "evt-copy",
      source: "claude",
      role: "user",
      content,
      ...(author ?? {}),
    };
  }

  function mounted(event: UserMessageEvent): HTMLElement {
    const root = document.createElement("div");
    m.render(root, renderUserMessage(event));
    return root;
  }

  afterEach(() => {
    setParticipantsForTesting(null, []);
    Reflect.deleteProperty(navigator, "clipboard");
  });

  it("copies what the bubble shows: the typed words, then any attachments", () => {
    expect(copyableUserText("  just words \n")).toBe("just words");
    expect(copyableUserText(buildMessageWithAttachments("here you go", [IMAGE_PATH]))).toBe(
      `here you go\n\n${ATTACHMENT_MARKDOWN}`,
    );
    expect(copyableUserText(buildMessageWithAttachments("", [IMAGE_PATH]))).toBe(ATTACHMENT_MARKDOWN);
  });

  it("copies a dictated message without the note it carries for the model", () => {
    expect(copyableUserText(withDictationNote("rename the parser module"))).toBe("rename the parser module");
    expect(copyableUserText(buildMessageWithAttachments(withDictationNote("here you go"), [IMAGE_PATH]))).toBe(
      `here you go\n\n${ATTACHMENT_MARKDOWN}`,
    );
    expect(copyableUserText(DICTATION_NOTE)).toBe("");
  });

  it("puts the viewer's own message on the clipboard from a button left of their bubble", async () => {
    const writeText = vi.fn((_text: string) => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const root = mounted(sent(withDictationNote("Please copy\nthese two lines")));

    const bubble = root.querySelector(".message-user-bubble");
    expect(bubble?.className).toContain("group/copyhost");
    const button = bubble?.querySelector<HTMLButtonElement>(":scope > button[data-copy-message]");
    expect(button?.className).toContain("right-full");
    button?.click();
    await Promise.resolve();

    expect(writeText).toHaveBeenCalledExactlyOnceWith("Please copy\nthese two lines");
  });

  it("puts another person's button on the right of their bubble", () => {
    setParticipantsForTesting("user:owner-1", [
      personFixture("user:owner-1", "Josh", { is_owner: true }),
      personFixture("user:bob-2", "Bob"),
    ]);
    const root = mounted(sent("from Bob", { author: "user:bob-2", author_name: "Bob" }));

    expect(root.querySelector(".message-author")?.textContent).toBe("Bob");
    const button = root.querySelector(".message-user-bubble > button[data-copy-message]");
    expect(button?.className).toContain("left-full");
  });

  it("draws no copy button on a bubble with nothing to copy", () => {
    expect(mounted(sent(DICTATION_NOTE)).querySelector("[data-copy-message]")).toBeNull();
  });
});
