// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";

import type { NoteDraft } from "../models/api";
import { noteOf } from "../testing/records";
import { DiscardDialog, NoteForm, draftOf, type NoteFormState } from "./NoteForm";

afterEach(() => unmountViews());

function mountForm(form: NoteFormState) {
  const calls = { saves: 0, cancels: 0, loads: 0, drafts: [] as NoteDraft[] };
  const root = mountView(() =>
    m(NoteForm, {
      form,
      isSaving: false,
      buttons: { submitLabel: "Save", onCancel: () => (calls.cancels += 1) },
      onChange: (draft) => {
        calls.drafts.push(draft);
        form.draft = draft;
      },
      onSave: () => (calls.saves += 1),
      onLoadNewVersion: () => (calls.loads += 1),
    }),
  );
  return { root, calls };
}

function field(root: HTMLElement, name: string): HTMLInputElement | HTMLTextAreaElement {
  return root.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[data-field="${name}"]`)!;
}

describe("draftOf", () => {
  it("starts the form from the note's own fields", () => {
    expect(draftOf(noteOf({ why: "said so", how: "always" }))).toEqual({
      title: "Tea",
      summary: "Likes green tea",
      kind: "user",
      body: "The user likes green tea.",
      why: "said so",
      how: "always",
    });
  });
});

describe("NoteForm", () => {
  it("edits each field into the draft", () => {
    const { root, calls } = mountForm({
      draft: draftOf(noteOf()),
      error: null,
      newVersion: null,
      originalKind: "user",
    });
    const title = field(root, "title");
    expect(title.value).toBe("Tea");
    title.value = "Green tea";
    title.dispatchEvent(new Event("input"));
    const body = field(root, "body");
    body.value = "Loose leaf only.";
    body.dispatchEvent(new Event("input"));
    expect(calls.drafts[calls.drafts.length - 1]).toMatchObject({ title: "Green tea", body: "Loose leaf only." });
  });

  it("keeps a type it does not know among the choices, chosen, until another is picked", () => {
    const { root, calls } = mountForm({
      draft: draftOf(noteOf({ kind: "preference" })),
      error: null,
      newVersion: null,
      originalKind: "preference",
    });
    const chosen = root.querySelector('[role="radio"][aria-checked="true"]')!;
    expect(chosen.textContent).toBe("preference");
    root.querySelector<HTMLButtonElement>('[data-segment="feedback"]')!.click();
    expect(calls.drafts[calls.drafts.length - 1].kind).toBe("feedback");
  });

  it("says why the draft was refused under the form", () => {
    const { root } = mountForm({
      draft: draftOf(noteOf({ summary: "" })),
      error: "Add a one-line summary.",
      newVersion: null,
      originalKind: "user",
    });
    expect(root.querySelector("[data-form-error]")?.textContent).toBe("Add a one-line summary.");
  });

  it("says the memory changed meanwhile, keeps what was typed, and offers the new version", () => {
    const typed = { ...draftOf(noteOf()), summary: "Loves green tea" };
    const { root, calls } = mountForm({
      draft: typed,
      error: null,
      newVersion: noteOf({ summary: "Drinks oolong", version: "v2" }),
      originalKind: "user",
    });
    const conflict = root.querySelector("[data-conflict]")!;
    expect(conflict.textContent).toContain("This memory changed while you were editing.");
    expect(field(root, "summary").value).toBe("Loves green tea");
    [...conflict.querySelectorAll("button")].find((button) => button.textContent === "Load the new version")!.click();
    expect(calls.loads).toBe(1);
  });

  it("saves and cancels from its buttons", () => {
    const { root, calls } = mountForm({
      draft: draftOf(noteOf()),
      error: null,
      newVersion: null,
      originalKind: "user",
    });
    root.querySelector<HTMLFormElement>("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    [...root.querySelectorAll("button")].find((button) => button.textContent === "Cancel")!.click();
    expect(calls).toMatchObject({ saves: 1, cancels: 1 });
  });
});

describe("DiscardDialog", () => {
  it("asks before throwing the typed text away", () => {
    const answers: boolean[] = [];
    const root = mountView(() => m(DiscardDialog, { onAnswer: (isDiscarded) => answers.push(isDiscarded) }));
    expect(root.textContent).toContain("Discard your changes?");
    const buttons = [...root.querySelectorAll("button")];
    buttons.find((button) => button.textContent === "Keep editing")!.click();
    buttons.find((button) => button.textContent === "Discard")!.click();
    expect(answers).toEqual([false, true]);
  });
});
