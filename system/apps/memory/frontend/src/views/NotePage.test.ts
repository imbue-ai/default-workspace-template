// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";

import { noteOf, rowOf } from "../testing/records";
import { draftOf } from "./NoteForm";
import { MissingNote, NotePage, type NotePageAttrs } from "./NotePage";

afterEach(() => {
  unmountViews();
  document.head.querySelectorAll('meta[name="memory-chat-label"]').forEach((meta) => meta.remove());
});

function mountNote(patch: Partial<NotePageAttrs> = {}) {
  const calls = { edits: 0, removes: 0, leaves: 0 };
  const attrs: NotePageAttrs = {
    note: noteOf(),
    row: rowOf(),
    isReadOnly: false,
    form: null,
    isBusy: false,
    onEdit: () => (calls.edits += 1),
    onRemove: () => (calls.removes += 1),
    onLeave: (event) => {
      event.preventDefault();
      calls.leaves += 1;
    },
    onFormChange: () => undefined,
    onSave: () => undefined,
    onCancelEdit: () => undefined,
    onLoadNewVersion: () => undefined,
    ...patch,
  };
  const root = mountView(() => m(NotePage, attrs));
  return { root, calls };
}

function button(root: HTMLElement, label: string): HTMLButtonElement | undefined {
  return [...root.querySelectorAll<HTMLButtonElement>("button")].find((each) => each.textContent === label);
}

describe("NotePage", () => {
  it("shows the memory's title, type, summary and text, and why and how when it has them", () => {
    const { root } = mountNote({
      note: noteOf({ kind: "feedback", why: "Long answers bury the point.", how: "Lead with the answer." }),
    });
    expect(root.querySelector("h1")?.textContent).toBe("Tea");
    expect(root.querySelector("header .badge")?.textContent).toBe("Feedback");
    expect(root.textContent).toContain("Likes green tea");
    expect(root.textContent).toContain("The user likes green tea.");
    expect(root.querySelector("[data-why]")?.textContent).toContain("Long answers bury the point.");
    expect(root.querySelector("[data-how]")?.textContent).toContain("Lead with the answer.");
  });

  it("shows the saved file rendered: its front matter's fields, then its markdown, with nothing in it run", () => {
    const raw =
      "---\nname: tea\ndescription: Likes green tea\n---\n\n<img src=x onerror=alert(1)> **bold**\n\n<script>alert(2)</script>\n";
    const { root } = mountNote({ note: noteOf({ raw }) });
    const saved = root.querySelector("details[data-raw]")!;
    expect(saved.querySelector("summary")?.textContent).toContain("Show the saved file");
    expect(saved.querySelector("[data-front-matter]")?.textContent).toBe("name: tea\ndescription: Likes green tea");
    expect(saved.querySelector(".markdown-content strong")?.textContent).toBe("bold");
    expect(saved.querySelector("img")).toBeNull();
    expect(saved.querySelector("script")).toBeNull();
  });

  it("links the chat that saved it on the chat app's origin", () => {
    const meta = document.createElement("meta");
    meta.name = "memory-chat-label";
    meta.content = "chat-x7k9q2w1";
    document.head.appendChild(meta);
    const { root } = mountNote({ row: rowOf({ saved_by_chat_id: "agent-1" }) });
    const link = root.querySelector<HTMLAnchorElement>("a[data-saved-by]")!;
    expect(link.href).toMatch(/^http:\/\/chat-x7k9q2w1\.[^/]+\/\?chat=agent-1$/);
  });

  it("names no chat when none is known to have saved it", () => {
    const { root } = mountNote({ row: rowOf({ saved_by_chat_id: null }) });
    expect(root.querySelector("a[data-saved-by]")).toBeNull();
  });

  it("offers Edit and Remove", () => {
    const { root, calls } = mountNote();
    button(root, "Edit")!.click();
    button(root, "Remove")!.click();
    expect(calls).toMatchObject({ edits: 1, removes: 1 });
  });

  it("offers no control that changes the memory in a preview", () => {
    const { root } = mountNote({ isReadOnly: true });
    expect(button(root, "Edit")).toBeUndefined();
    expect(button(root, "Remove")).toBeUndefined();
  });

  it("draws the form in place of the text while it is edited, and asks the app before leaving", () => {
    const note = noteOf();
    const { root, calls } = mountNote({
      note,
      form: { draft: draftOf(note), error: null, newVersion: null, originalKind: note.kind },
    });
    expect(root.querySelector("form.note-form")).not.toBeNull();
    expect(button(root, "Edit")).toBeUndefined();
    root.querySelector<HTMLAnchorElement>("nav a")!.click();
    expect(calls.leaves).toBe(1);
  });
});

describe("MissingNote", () => {
  it("says the memory is no longer here and leads back to the list", () => {
    const root = mountView(() => m(MissingNote));
    expect(root.textContent).toContain("This memory is no longer here.");
    expect(root.querySelector<HTMLAnchorElement>("a[data-back]")?.getAttribute("href")).toBe("/");
  });
});
