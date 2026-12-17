// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { changeOf, listingOf, noteOf, rowOf } from "../testing/records";
import { App, AppModel, REFRESH_MS, type AppHost } from "./App";

/** What the server answers each route with: a status and a JSON body (undefined: no body). */
interface Answer {
  status: number;
  body?: unknown;
}

const requests: string[] = [];
const bodies: unknown[] = [];
let answers: Record<string, () => Answer> = {};

function answerWith(route: string, body: unknown, status = 200): void {
  answers[route] = () => ({ status, body });
}

function refuse(route: string, status: number, detail: string): void {
  answers[route] = () => ({ status, body: { detail } });
}

interface TestHost extends AppHost {
  locations: [string, string][];
  replaced: string[];
  navigated: string[];
  isShown: boolean;
}

function host(): TestHost {
  const page: TestHost = {
    locations: [],
    replaced: [],
    navigated: [],
    isShown: true,
    reportLocation: (path, title) => page.locations.push([path, title]),
    replacePath: (path) => page.replaced.push(path),
    navigate: (path) => page.navigated.push(path),
    isVisible: () => page.isShown,
  };
  return page;
}

const models: AppModel[] = [];

async function loaded(pathname: string, page: TestHost = host()): Promise<AppModel> {
  const model = new AppModel(pathname, page, () => m.redraw());
  models.push(model);
  await model.load();
  return model;
}

function mountApp(model: AppModel): HTMLElement {
  return mountView(() => m(App, { model, connection: null }));
}

/** Let every pending fetch and the continuations after it run. */
async function settle(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

function button(root: ParentNode, label: string): HTMLButtonElement | undefined {
  return [...root.querySelectorAll<HTMLButtonElement>("button")].find((each) => each.textContent === label);
}

function editTitle(root: HTMLElement, title: string): void {
  const field = root.querySelector<HTMLInputElement>('[data-field="title"]')!;
  field.value = title;
  field.dispatchEvent(new Event("input"));
}

beforeEach(() => {
  vi.useFakeTimers();
  requests.length = 0;
  bodies.length = 0;
  answers = {};
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const route = `${init?.method ?? "GET"} ${url}`;
    requests.push(route);
    bodies.push(typeof init?.body === "string" ? JSON.parse(init.body) : undefined);
    const answer = answers[route]?.() ?? { status: 404, body: { detail: `no answer scripted for ${route}` } };
    return Promise.resolve(
      new Response(answer.body === undefined ? null : JSON.stringify(answer.body), {
        status: answer.status,
        headers: { "Content-Type": "application/json" },
      }),
    );
  });
});

afterEach(() => {
  for (const model of models.splice(0)) model.dispose();
  unmountViews();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("the list", () => {
  it("reports where it is at once", async () => {
    answerWith("GET /api/memory", listingOf([rowOf()]));
    const page = host();
    await loaded("/", page);
    expect(page.locations).toEqual([["/", "Memory"]]);
  });

  it("re-reads every 5 seconds while it is shown, and at once when the window is focused", async () => {
    answerWith("GET /api/memory", listingOf([rowOf()]));
    const page = host();
    const model = await loaded("/", page);
    expect(requests).toEqual(["GET /api/memory"]);
    await vi.advanceTimersByTimeAsync(REFRESH_MS);
    await settle();
    expect(requests).toHaveLength(2);

    // Hidden, it waits; shown again, the next tick reads.
    page.isShown = false;
    await vi.advanceTimersByTimeAsync(REFRESH_MS * 3);
    await settle();
    expect(requests).toHaveLength(2);
    page.isShown = true;
    model.refreshNow();
    await settle();
    expect(requests).toHaveLength(3);
  });

  it("starts no second read while one is under way (the window's focus and its first load come together)", async () => {
    answerWith("GET /api/memory", listingOf([rowOf()]));
    const model = new AppModel("/", host(), () => undefined);
    models.push(model);
    const first = model.load();
    model.refreshNow();
    await first;
    await settle();
    expect(requests).toEqual(["GET /api/memory"]);
  });

  it("shows the shared failure sentence and Try again when the list does not load, and tries again", async () => {
    refuse("GET /api/memory", 500, "boom");
    const model = await loaded("/");
    const root = mountApp(model);
    expect(root.querySelector(".failure-state-message")?.textContent).toBe("Your memories couldn't load.");
    answerWith("GET /api/memory", listingOf([rowOf()]));
    button(root, "Try again")!.click();
    await settle();
    m.redraw.sync();
    expect(root.querySelectorAll("a.memory-row")).toHaveLength(1);
  });

  it("tells a visitor that only the owner can see the memories, with no Try again", async () => {
    refuse("GET /api/memory", 403, "Only this workspace's owner can see its memories.");
    const model = await loaded("/");
    const root = mountApp(model);
    expect(root.textContent).toContain("Only this workspace's owner can see its memories.");
    expect(button(root, "Try again")).toBeUndefined();
    // Nothing more to read: the refusal stands.
    await vi.advanceTimersByTimeAsync(REFRESH_MS * 2);
    expect(requests).toHaveLength(1);
  });

  it("adds a memory from the dialog and reads the list again", async () => {
    answerWith("GET /api/memory", listingOf([]));
    const model = await loaded("/");
    const root = mountApp(model);
    button(root, "Add memory")!.click();
    m.redraw.sync();
    const dialog = root.querySelector<HTMLElement>(".modal-card")!;
    editTitle(dialog, "Tea");
    answerWith("POST /api/memory/notes", noteOf(), 201);
    answerWith("GET /api/memory", listingOf([rowOf()]));
    dialog.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(requests).toEqual(["GET /api/memory", "POST /api/memory/notes", "GET /api/memory"]);
    expect(bodies[1]).toMatchObject({ title: "Tea", kind: "user" });
    expect(root.querySelector(".modal-card")).toBeNull();
    expect(root.querySelectorAll("a.memory-row")).toHaveLength(1);
  });

  it("puts the Add dialog's buttons in the dialog's own action row, where Add memory submits the form", async () => {
    answerWith("GET /api/memory", listingOf([]));
    const model = await loaded("/");
    const root = mountApp(model);
    button(root, "Add memory")!.click();
    m.redraw.sync();
    const card = root.querySelector<HTMLElement>(".modal-card")!;
    const actions = card.querySelector<HTMLElement>(".modal-actions")!;
    expect([...actions.querySelectorAll("button")].map((each) => each.textContent)).toEqual(["Cancel", "Add memory"]);
    // The form holds no button row of its own, and its fields scroll inside the window.
    expect(card.querySelector("form button[data-save]")).toBeNull();
    expect(card.querySelector("form")?.closest("[data-scrolls]")).not.toBeNull();
    editTitle(card, "Tea");
    answerWith("POST /api/memory/notes", noteOf(), 201);
    button(actions, "Add memory")!.click();
    await settle();
    expect(requests).toContain("POST /api/memory/notes");
  });

  it("shows the server's sentence for people, not its developer reason, when it gives both", async () => {
    answerWith("GET /api/memory", listingOf([]));
    const model = await loaded("/");
    const root = mountApp(model);
    button(root, "Add memory")!.click();
    m.redraw.sync();
    answers["POST /api/memory/notes"] = () => ({
      status: 400,
      body: { detail: "field 'title': Field required", user_facing_message: "Give the note a title." },
    });
    root.querySelector(".modal-card form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(root.querySelector(".modal-card [data-form-error]")?.textContent).toBe("Give the note a title.");
  });

  it("keeps the dialog open with the server's sentence for a draft it refuses", async () => {
    answerWith("GET /api/memory", listingOf([]));
    const model = await loaded("/");
    const root = mountApp(model);
    button(root, "Add memory")!.click();
    m.redraw.sync();
    refuse("POST /api/memory/notes", 400, "Add a one-line summary.");
    root.querySelector(".modal-card form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(root.querySelector(".modal-card [data-form-error]")?.textContent).toBe("Add a one-line summary.");
  });
});

describe("a memory", () => {
  function scriptTea(patch = {}): void {
    answerWith("GET /api/memory/notes/tea", noteOf(patch));
    answerWith("GET /api/memory", listingOf([rowOf({ saved_by_chat_id: "agent-1" })]));
  }

  it("opens the memory a link names, with its list row, and names the window after it", async () => {
    scriptTea();
    const page = host();
    const model = await loaded("/notes/tea", page);
    const root = mountApp(model);
    expect(root.querySelector("h1")?.textContent).toBe("Tea");
    expect(root.querySelector("a[data-saved-by]")).not.toBeNull();
    expect(page.locations[page.locations.length - 1]).toEqual(["/notes/tea", "Tea"]);
  });

  it("tells the shell again only when the memory's title or address changed", async () => {
    scriptTea();
    const page = host();
    await loaded("/notes/tea", page);
    const reports = page.locations.length;
    await vi.advanceTimersByTimeAsync(REFRESH_MS);
    await settle();
    expect(requests.filter((request) => request === "GET /api/memory/notes/tea")).toHaveLength(2);
    expect(page.locations).toHaveLength(reports);
  });

  it("says a memory that is gone is no longer here, with a way back", async () => {
    refuse("GET /api/memory/notes/gone", 404, "There is no memory called 'gone'.");
    answerWith("GET /api/memory", listingOf([]));
    const model = await loaded("/notes/gone");
    const root = mountApp(model);
    expect(root.textContent).toContain("This memory is no longer here.");
    expect(root.querySelector("a[data-back]")?.getAttribute("href")).toBe("/");
  });

  it("follows a memory written into the index to the note it became", async () => {
    answerWith("GET /api/memory/notes/index-1a2b", noteOf({ id: "likes-tea" }));
    answerWith("GET /api/memory", listingOf([rowOf({ note_id: "likes-tea" })]));
    const page = host();
    await loaded("/notes/index-1a2b", page);
    expect(page.replaced).toEqual(["/notes/likes-tea"]);
  });

  it("saves from the version it opened, and the address follows a new title's id", async () => {
    scriptTea();
    const page = host();
    const model = await loaded("/notes/tea", page);
    const root = mountApp(model);
    button(root, "Edit")!.click();
    m.redraw.sync();
    editTitle(root, "Green tea");
    answerWith("PUT /api/memory/notes/tea", noteOf({ id: "green-tea", title: "Green tea", version: "v2" }));
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(bodies[requests.indexOf("PUT /api/memory/notes/tea")]).toEqual({
      version: "v1",
      draft: {
        title: "Green tea",
        summary: "Likes green tea",
        kind: "user",
        body: "The user likes green tea.",
        why: "",
        how: "",
      },
    });
    expect(root.querySelector("form")).toBeNull();
    expect(root.querySelector("h1")?.textContent).toBe("Green tea");
    expect(page.replaced).toEqual(["/notes/green-tea"]);
    expect(page.locations[page.locations.length - 1]).toEqual(["/notes/green-tea", "Green tea"]);
  });

  it("keeps what was typed when the memory changed meanwhile, and loads the new version on request", async () => {
    scriptTea();
    const model = await loaded("/notes/tea");
    const root = mountApp(model);
    button(root, "Edit")!.click();
    m.redraw.sync();
    editTitle(root, "Green tea");
    const now = noteOf({ title: "Oolong", version: "v2" });
    answerWith("PUT /api/memory/notes/tea", { detail: "This memory changed since it was opened.", note: now }, 409);
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    m.redraw.sync();
    expect(root.querySelector("[data-conflict]")?.textContent).toContain(
      "This memory changed while you were editing.",
    );
    expect(root.querySelector<HTMLInputElement>('[data-field="title"]')?.value).toBe("Green tea");

    button(root, "Load the new version")!.click();
    m.redraw.sync();
    expect(root.querySelector<HTMLInputElement>('[data-field="title"]')?.value).toBe("Oolong");
    expect(root.querySelector("[data-conflict]")).toBeNull();
    answerWith("PUT /api/memory/notes/tea", now);
    root.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await settle();
    expect((bodies[bodies.length - 1] as { version: string }).version).toBe("v2");
  });

  it("asks before leaving with unsaved edits, and leaves only once told to discard them", async () => {
    scriptTea();
    const page = host();
    const model = await loaded("/notes/tea", page);
    const root = mountApp(model);
    button(root, "Edit")!.click();
    m.redraw.sync();
    editTitle(root, "Green tea");
    m.redraw.sync();
    root.querySelector<HTMLAnchorElement>("a[data-back]")!.click();
    m.redraw.sync();
    expect(root.textContent).toContain("Discard your changes?");
    expect(page.navigated).toEqual([]);
    button(root, "Keep editing")!.click();
    m.redraw.sync();
    expect(root.querySelector<HTMLInputElement>('[data-field="title"]')?.value).toBe("Green tea");

    root.querySelector<HTMLAnchorElement>("a[data-back]")!.click();
    m.redraw.sync();
    button(root, "Discard")!.click();
    expect(page.navigated).toEqual(["/"]);
  });

  it("says it holds unsaved text only once something was typed, so closing the window can ask", async () => {
    scriptTea();
    const model = await loaded("/notes/tea");
    const root = mountApp(model);
    button(root, "Edit")!.click();
    m.redraw.sync();
    expect(model.hasUnsavedText()).toBe(false);
    editTitle(root, "Green tea");
    expect(model.hasUnsavedText()).toBe(true);
  });

  it("leaves with no question when nothing was changed", async () => {
    scriptTea();
    const page = host();
    const model = await loaded("/notes/tea", page);
    const root = mountApp(model);
    button(root, "Edit")!.click();
    m.redraw.sync();
    const back = root.querySelector<HTMLAnchorElement>("a[data-back]")!;
    const click = new MouseEvent("click", { bubbles: true, cancelable: true });
    back.dispatchEvent(click);
    expect(click.defaultPrevented).toBe(false);
    expect(model.isAskingToDiscard()).toBe(false);
  });

  it("removes the memory once confirmed, naming the version it showed, and goes back to the list", async () => {
    scriptTea();
    const page = host();
    const model = await loaded("/notes/tea", page);
    const root = mountApp(model);
    button(root, "Remove")!.click();
    m.redraw.sync();
    expect(root.querySelector(".modal-card strong")?.textContent).toBe("Tea");
    expect(root.textContent).toContain("Backups and earlier conversations may still contain it.");
    answerWith("DELETE /api/memory/notes/tea", undefined, 204);
    button(root.querySelector(".modal-card")!, "Remove")!.click();
    await settle();
    expect(requests).toContain("DELETE /api/memory/notes/tea");
    expect(bodies[requests.indexOf("DELETE /api/memory/notes/tea")]).toEqual({ version: "v1" });
    expect(page.navigated).toEqual(["/"]);
  });

  it("sends nothing when the removal is cancelled", async () => {
    scriptTea();
    const model = await loaded("/notes/tea");
    const root = mountApp(model);
    button(root, "Remove")!.click();
    m.redraw.sync();
    button(root, "Cancel")!.click();
    await settle();
    expect(requests.filter((request) => request.startsWith("DELETE"))).toEqual([]);
  });

  it("tells a visitor that only the owner can see the memories", async () => {
    refuse("GET /api/memory/notes/tea", 403, "Only this workspace's owner can see its memories.");
    refuse("GET /api/memory", 403, "Only this workspace's owner can see its memories.");
    const model = await loaded("/notes/tea");
    const root = mountApp(model);
    expect(root.textContent).toContain("Only this workspace's owner can see its memories.");
    expect(button(root, "Try again")).toBeUndefined();
  });

  it("does not re-read under the open editor", async () => {
    scriptTea();
    const model = await loaded("/notes/tea");
    const root = mountApp(model);
    const reads = requests.length;
    button(root, "Edit")!.click();
    await vi.advanceTimersByTimeAsync(REFRESH_MS * 3);
    await settle();
    expect(requests).toHaveLength(reads);
  });
});

describe("the recent changes", () => {
  function scriptChanges(): void {
    answerWith("GET /api/memory/changes", { changes: [changeOf({ change_id: "c1" })] });
    answerWith("GET /api/memory", listingOf([rowOf()]));
  }

  it("undoes a change and reads the list again", async () => {
    scriptChanges();
    const model = await loaded("/changes");
    const root = mountApp(model);
    answerWith("POST /api/memory/changes/c1/undo", changeOf({ change_id: "c1", can_undo: false }));
    button(root, "Undo")!.click();
    await settle();
    const undoAt = requests.indexOf("POST /api/memory/changes/c1/undo");
    expect(bodies[undoAt]).toEqual({ is_forced: false });
    expect(requests.slice(undoAt + 1)).toContain("GET /api/memory/changes");
  });

  it("gives the reason a change since stops the undo, and undoes it anyway on request", async () => {
    scriptChanges();
    const model = await loaded("/changes");
    const root = mountApp(model);
    refuse("POST /api/memory/changes/c1/undo", 409, "Changed again since: tea.md.");
    button(root, "Undo")!.click();
    await settle();
    m.redraw.sync();
    expect(root.querySelector("[data-undo-conflict]")?.textContent).toContain("Changed again since: tea.md.");
    answerWith("POST /api/memory/changes/c1/undo", changeOf({ change_id: "c1", can_undo: false }));
    button(root, "Undo anyway")!.click();
    await settle();
    m.redraw.sync();
    expect(bodies[requests.lastIndexOf("POST /api/memory/changes/c1/undo")]).toEqual({ is_forced: true });
    expect(root.querySelector("[data-undo-conflict]")).toBeNull();
  });

  it("says why a change cannot be undone, and asks to try again when the index kept changing", async () => {
    scriptChanges();
    const model = await loaded("/changes");
    const root = mountApp(model);
    refuse("POST /api/memory/changes/c1/undo", 400, "The change to 'Tea' cannot be undone.");
    button(root, "Undo")!.click();
    await settle();
    m.redraw.sync();
    expect(root.querySelector(".toast")?.textContent).toContain("The change to 'Tea' cannot be undone.");

    refuse(
      "POST /api/memory/changes/c1/undo",
      503,
      "The memory index kept changing, so nothing was saved. Try again.",
    );
    button(root, "Undo")!.click();
    await settle();
    m.redraw.sync();
    expect(root.textContent).toContain("The memory index kept changing, so nothing was saved. Try again.");
  });
});
