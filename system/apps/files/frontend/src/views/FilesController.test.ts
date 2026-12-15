// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import m from "mithril";

import type { AskDelivery, ShellConnection, StartOutcome } from "@imbue/workspace-ui/src/app_contract";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";

import * as server from "../models/server";
import type { Entry } from "../models/server";
import { fileEntry, folderEntry, httpFailure } from "../testing/records";
import { FilesApp } from "./FilesApp";
import { FilesController } from "./FilesController";

// Uploads go up through an XMLHttpRequest, which jsdom does not answer.
vi.mock("../models/server", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../models/server")>()),
  uploadFile: vi.fn(),
}));

const HOME = "/home/";

function framedConnection(): ShellConnection {
  const connection: ShellConnection = {
    isFramed: true,
    hasShell: () => true,
    focused: vi.fn(),
    location: vi.fn(),
    openPath: vi.fn(),
    startWithText: vi.fn(),
    askAgent: vi.fn(),
    canReportBug: () => false,
    reportBug: vi.fn(),
    draftText: vi.fn(),
    showCoachCard: vi.fn(),
    agentWorking: vi.fn(),
    avatarHold: vi.fn(),
    avatarFlight: vi.fn(),
    firstRunProviderStep: vi.fn(),
    firstConversationStep: vi.fn(),
    startTour: vi.fn(),
    reportOnboardingActivity: vi.fn(),
    sendMessage: vi.fn(),
    openLink: vi.fn(),
    reportContentHeight: vi.fn(),
    disconnect: vi.fn(),
  };
  return connection;
}

/** What the server answers a request that succeeds: the folders' stamps, else the shares (an empty set of each). */
function answered(url: string): Response {
  const body = url.includes("/__files/api/stamps") ? { stamps: {} } : { shares: [], syncs: [] };
  return new Response(JSON.stringify(body), { status: 200 });
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => answered(url)),
  );
  window.matchMedia = vi.fn(
    (query: string) =>
      ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
});

afterEach(() => {
  unmountViews();
  vi.unstubAllGlobals();
  // The view a test chose is kept with the other preferences.
  window.localStorage.clear();
  Reflect.deleteProperty(Element.prototype, "scrollTo");
});

describe("opening a file in a window of its own", () => {
  it("asks the shell for the file's window", () => {
    const connection = framedConnection();
    const app = new FilesController(HOME, { exists: true, entries: [] }, connection);

    app.openPage("/home/notes.md", "view");

    expect(connection.openPath).toHaveBeenCalledWith("/home/notes.md?view", "focus");
    expect(app.model.toasts.current()).toEqual([]);
  });

  it("says a file whose location is too long for a window is to be downloaded, and asks the shell for nothing", () => {
    const connection = framedConnection();
    const deep = `${HOME}${"a".repeat(2100)}/`;
    const app = new FilesController(deep, { exists: true, entries: [fileEntry(deep, "notes.md")] }, connection);

    app.openPage(`${deep}notes.md`, "view");

    expect(connection.openPath).not.toHaveBeenCalled();
    expect(app.model.toasts.current().map((toast) => toast.message)).toEqual([
      "This file's location is too long to open in a window of its own. Download it from the folder instead.",
    ]);
  });
});

describe("asking an agent to free up space", () => {
  it("sends the ask to the main chat, since a new one would need disk", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) =>
        init?.method === "MKCOL"
          ? new Response(
              JSON.stringify({
                detail: "MKCOL: [Errno 28]",
                user_facing_message: "This workspace is out of disk space.",
                kind: "out_of_space",
              }),
              { status: 507 },
            )
          : answered(url),
      ),
    );
    const askAgent = vi.fn(async (): Promise<StartOutcome> => ({ isOpened: true }));
    const connection: ShellConnection = { ...framedConnection(), askAgent };
    const app = new FilesController(HOME, { exists: true, entries: [] }, connection);
    await app.model.createFolder();

    const handOff = app.model.toasts.current()[0].actions[0].run();

    await vi.waitFor(() => expect(askAgent).toHaveBeenCalledTimes(1));
    expect(askAgent.mock.calls[0]).toEqual([expect.stringContaining("Free up disk space"), "main-chat"]);
    // Delivered, so the toasts take this one down.
    await expect(handOff).resolves.toBe("delivered");
  });
});

describe("a folder that cannot be listed", () => {
  const LISTING_FAILED = "Couldn't open this folder.";

  const LISTING_REASON = "GET /home/: [Errno 5] Input/output error";

  /** A Files window on a folder the server answers `listing` for, shown as `viewMode` lays it out. */
  async function openedOn(
    listing: { status: number; body: Record<string, unknown> },
    connection: ShellConnection,
    viewMode: "icons" | "columns" = "icons",
  ): Promise<HTMLElement> {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.endsWith("?json") ? new Response(JSON.stringify(listing.body), { status: listing.status }) : answered(url),
      ),
    );
    const app = new FilesController(HOME, undefined, connection);
    app.model.setViewMode(viewMode);
    app.model.start();
    return mountView(() => m(FilesApp, { app }));
  }

  const LISTING_DETAILS = `Tried to open the folder /home/\nHTTP 500\n${LISTING_REASON}`;

  async function failedListing(): Promise<{ connection: ShellConnection; root: HTMLElement }> {
    const connection = { ...framedConnection(), canReportBug: () => true };
    const root = await openedOn({ status: 500, body: { detail: LISTING_REASON } }, connection);
    await vi.waitFor(() => expect(root.querySelector(".files-listing-failed")?.textContent).toContain(LISTING_FAILED));
    return { connection, root };
  }

  function buttonsIn(root: HTMLElement, selector: string): (string | null)[] {
    return Array.from(root.querySelectorAll(`${selector} button`), (button) => button.textContent);
  }

  it("offers Try again and an agent, with no Report a bug beside it, and names the folder behind See details", async () => {
    const { root } = await failedListing();

    expect(buttonsIn(root, ".files-listing-failed")).toEqual(["Try again", "Ask an agent to fix this"]);
    // The window shows the folder rather than says it in its sentence.
    expect(root.querySelector(".files-listing-failed .see-details pre")?.textContent).toBe(LISTING_DETAILS);
  });

  it("asks an agent to fix it through the shell", async () => {
    const askAgent = vi.fn((_text: string) => new Promise<StartOutcome>(() => undefined));
    const connection = { ...framedConnection(), canReportBug: () => true, askAgent };
    const root = await openedOn({ status: 500, body: { detail: LISTING_REASON } }, connection);
    await vi.waitFor(() =>
      expect(buttonsIn(root, ".files-listing-failed")).toEqual(["Try again", "Ask an agent to fix this"]),
    );

    const ask = root.querySelector(".files-listing-failed .ask-agent-to-fix") as HTMLButtonElement;
    ask.click();
    m.redraw.sync();

    expect([ask.textContent, ask.disabled]).toEqual(["Asking an agent…", true]);
    expect(connection.startWithText).not.toHaveBeenCalled();
    const [task] = askAgent.mock.calls[0];
    expect(task).toMatch(/^Imbue Studio showed the user this failure: Couldn't open this folder\./);
    expect(task).toContain(LISTING_DETAILS);
    expect(root.querySelector(".files-listing-failed .report-bug")).toBeNull();
  });

  it("keeps a pending ask while the folder is listed again and fails the same way", async () => {
    const askAgent = vi.fn((_text: string) => new Promise<StartOutcome>(() => undefined));
    const connection = { ...framedConnection(), askAgent };
    const root = await openedOn({ status: 500, body: { detail: LISTING_REASON } }, connection);
    await vi.waitFor(() => expect(root.querySelector(".files-listing-failed .ask-agent-to-fix")).not.toBeNull());
    root.querySelector<HTMLButtonElement>(".files-listing-failed .ask-agent-to-fix")?.click();
    m.redraw.sync();
    const listings = (): number => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith("?json")).length;
    const listedBefore = listings();

    // A window coming back to the front lists its folder again.
    window.dispatchEvent(new Event("focus"));
    await vi.waitFor(() => expect(listings()).toBeGreaterThan(listedBefore));
    await vi.waitFor(() => expect(root.querySelector(".files-listing-failed")?.textContent).toContain(LISTING_FAILED));
    m.redraw.sync();

    const ask = root.querySelector(".files-listing-failed .ask-agent-to-fix") as HTMLButtonElement;
    expect([ask.textContent, ask.disabled]).toEqual(["Asking an agent…", true]);
    expect(askAgent).toHaveBeenCalledTimes(1);
  });

  it("offers Try again and an agent for a column whose folder cannot be listed, and lists it again", async () => {
    // jsdom lays nothing out, so it scrolls nothing; the column view scrolls its last column into view.
    Element.prototype.scrollTo = vi.fn();
    const connection = { ...framedConnection(), canReportBug: () => true, askAgent: vi.fn() };
    const root = await openedOn({ status: 500, body: { detail: LISTING_REASON } }, connection, "columns");
    const lastColumn = ".files-column:last-child .files-column-failure";

    // Every column's folder fails to list here; each says so with its own buttons.
    await vi.waitFor(() => expect(buttonsIn(root, lastColumn)).toEqual(["Try again", "Ask an agent to fix this"]));
    expect(root.querySelector(`${lastColumn} .failure-state-message`)?.textContent).toBe(LISTING_FAILED);
    const listings = (): number => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith("?json")).length;
    const listedBefore = listings();

    root.querySelector<HTMLButtonElement>(`${lastColumn} .failure-state-action`)?.click();

    await vi.waitFor(() => expect(listings()).toBeGreaterThan(listedBefore));
  });

  it("offers an agent for a folder it has no permission to open", async () => {
    const connection = { ...framedConnection(), canReportBug: () => true, askAgent: vi.fn() };
    const root = await openedOn(
      {
        status: 403,
        body: {
          detail: "GET /home/: [Errno 13]",
          user_facing_message: "You don't have permission to open this.",
          kind: "permission_denied",
        },
      },
      connection,
    );

    await vi.waitFor(() =>
      expect(root.querySelector(".files-listing-failed")?.textContent).toContain(
        "Couldn't open this folder. You don't have permission to open this.",
      ),
    );
    expect(buttonsIn(root, ".files-listing-failed")).toEqual(["Try again", "Ask an agent to fix this"]);
  });

  it("offers only Try again for a computer that isn't answering, which the server calls routine", async () => {
    const said = "Your computer isn't answering. It may be asleep, or Imbue Studio may be closed.";
    const connection = { ...framedConnection(), canReportBug: () => true, askAgent: vi.fn() };
    const root = await openedOn(
      { status: 502, body: { detail: said, user_facing_message: said, routine: true } },
      connection,
    );

    await vi.waitFor(() => expect(root.querySelector(".files-listing-failed")?.textContent).toContain(said));
    expect(buttonsIn(root, ".files-listing-failed")).toEqual(["Try again"]);
  });
});

describe("what your computers share, when it cannot be read", () => {
  it("says so in the sidebar with Try again and an agent, and reads the shares again", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.includes("/__files/api/connections")
          ? new Response(JSON.stringify({ detail: "gateway: [Errno 5] Input/output error" }), { status: 500 })
          : answered(url),
      ),
    );
    const askAgent = vi.fn(async (_text: string): Promise<StartOutcome> => ({
      isOpened: true,
    }));
    const connection = { ...framedConnection(), canReportBug: () => true, askAgent };
    const app = new FilesController(HOME, undefined, connection);
    app.model.start();
    const root = mountView(() => m(FilesApp, { app }));
    const said = "Couldn't read what your computers share.";

    await vi.waitFor(() => {
      m.redraw.sync();
      expect(root.querySelector(".files-connected-failure .failure-state-message")?.textContent).toBe(said);
    });
    const buttons = Array.from(
      root.querySelectorAll(".files-connected-failure button"),
      (button) => button.textContent,
    );
    expect(buttons).toEqual(["Try again", "Ask an agent to fix this"]);

    root.querySelector<HTMLButtonElement>(".files-connected-failure .ask-agent-to-fix")?.click();
    const [task] = askAgent.mock.calls[0];
    expect(task).toMatch(/^Imbue Studio showed the user this failure: Couldn't read what your computers share\./);
    expect(task).toContain("HTTP 500\ngateway: [Errno 5] Input/output error");

    const reads = (): number =>
      vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes("/__files/api/connections")).length;
    const readBefore = reads();
    root.querySelector<HTMLButtonElement>(".files-connected-failure .failure-state-action")?.click();
    await vi.waitFor(() => expect(reads()).toBeGreaterThan(readBefore));
  });
});

describe("a name the folder window cannot use", () => {
  const PERMISSION = {
    detail: "MOVE /home/b.txt: [Errno 13] Permission denied",
    user_facing_message: "You don't have permission to change this.",
    kind: "permission_denied",
  };

  /** A Files window on HOME holding b.txt, whose server answers a HEAD with `headStatus` and a MOVE or MKCOL with
   *  `refusal` (a success when null). */
  function openedWindow(
    folder: string,
    entries: Entry[],
    headStatus: number,
    refusal: Record<string, unknown> | null,
  ): { app: FilesController; root: HTMLElement; sent: () => string[] } {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "HEAD") return new Response(null, { status: headStatus });
        if ((init?.method === "MOVE" || init?.method === "MKCOL") && refusal !== null) {
          return new Response(JSON.stringify(refusal), { status: 403 });
        }
        return answered(url);
      }),
    );
    const app = new FilesController(folder, { exists: true, entries }, framedConnection());
    const root = mountView(() => m(FilesApp, { app }));
    const sent = (): string[] =>
      vi.mocked(fetch).mock.calls.map(([, init]) => (init as RequestInit | undefined)?.method ?? "GET");
    return { app, root, sent };
  }

  async function renamed(app: FilesController, from: string, to: string): Promise<void> {
    app.model.startRename(from);
    app.model.setRenameDraft(to);
    await app.model.commitRename();
    m.redraw.sync();
  }

  it("toasts a refused rename with See details and an agent, and draws nothing under the file", async () => {
    const { app, root } = openedWindow(HOME, [fileEntry(HOME, "b.txt")], 404, PERMISSION);

    await renamed(app, "/home/b.txt", "c.txt");

    expect(root.querySelector(".files-rename-error")).toBeNull();
    expect(root.querySelector(".files-rename-field")).toBeNull();
    const toast = root.querySelector(".toast--lasting");
    expect(toast?.querySelector(".toast-message")?.textContent).toBe(
      'Couldn\'t rename "b.txt" to "c.txt". You don\'t have permission to change things in the folder it\'s in.',
    );
    expect(toast?.querySelector(".see-details pre")?.textContent).toContain(
      "Tried to rename /home/b.txt to /home/c.txt",
    );
    expect(toast?.querySelector(".ask-agent-to-fix")?.textContent).toBe("Ask an agent to fix this");
  });

  it("says a name already taken at the name field, with no toast and no agent", async () => {
    const { app, root, sent } = openedWindow(HOME, [fileEntry(HOME, "b.txt")], 200, null);

    await renamed(app, "/home/b.txt", "c.txt");

    expect(root.querySelector(".files-rename-error")?.textContent).toBe('"c.txt" is already taken.');
    expect(root.querySelectorAll("[data-toast]")).toHaveLength(0);
    expect(root.querySelector(".ask-agent-to-fix")).toBeNull();
    expect(sent()).not.toContain("MOVE");
  });

  it("keeps New Folder's dialog open on a name already taken, with no toast and no agent", async () => {
    const live = "/__remote/host-mac/Users/kim/";
    const { app, root, sent } = openedWindow(live, [folderEntry(live, "Drafts")], 404, null);

    const created = app.model.createFolder();
    m.redraw.sync();
    const dialog = root.querySelector('[data-dialog="new-name"]') as HTMLElement;
    const field = dialog.querySelector("input") as HTMLInputElement;
    field.value = "Drafts";
    field.dispatchEvent(new Event("input"));
    dialog.querySelector<HTMLButtonElement>('[data-dialog-action="create"]')?.click();
    await vi.waitFor(() => {
      m.redraw.sync();
      expect(field.getAttribute("aria-invalid")).toBe("true");
    });

    expect(dialog.textContent).toContain('"Drafts" is already taken.');
    expect(root.querySelector('[data-dialog="new-name"]')).toBe(dialog);
    expect(root.querySelectorAll("[data-toast]")).toHaveLength(0);
    expect(root.querySelector(".ask-agent-to-fix")).toBeNull();
    expect(sent()).not.toContain("MKCOL");
    app.dialogs.dismiss();
    await created;
  });
});

describe("the uploads panel, when uploads failed", () => {
  const DENIED = {
    detail: "PUT /home/a.png: [Errno 13]",
    user_facing_message: "You don't have permission to change this.",
    kind: "permission_denied",
  };
  const FULL = {
    detail: "PUT /home/a.png: [Errno 28]",
    user_facing_message: "This workspace is out of disk space.",
    kind: "out_of_space",
  };

  /** A Files window on HOME into which `names` were uploaded, each refused as `refusals` says (null: nothing answered),
   *  once every upload has settled. */
  async function uploaded(
    names: string[],
    refusals: (readonly [number, Record<string, unknown> | null])[],
    askAgent: ShellConnection["askAgent"] = vi.fn(async (): Promise<StartOutcome> => ({ isOpened: true })),
  ): Promise<HTMLElement> {
    for (const [status, body] of refusals) {
      vi.mocked(server.uploadFile).mockReturnValueOnce({
        done: Promise.reject(httpFailure(status, body)),
        abort: vi.fn(),
      });
    }
    const app = new FilesController(HOME, { exists: true, entries: [] }, { ...framedConnection(), askAgent });
    const root = mountView(() => m(FilesApp, { app }));
    await app.model.uploadInto(
      HOME,
      names.map((name) => ({ file: new File(["x"], name), relativePath: name })),
    );
    await vi.waitFor(() => {
      m.redraw.sync();
      expect(root.querySelector(".files-uploads-summary")?.textContent).toMatch(/failed$/);
    });
    return root;
  }

  it("offers one agent for the panel, told which files went into which folder and why each failed", async () => {
    const askAgent = vi.fn(async (_text: string, _delivery?: AskDelivery): Promise<StartOutcome> => ({
      isOpened: true,
    }));
    const root = await uploaded(
      ["a.png", "notes/b.txt"],
      [
        [403, DENIED],
        [500, { detail: "PUT /home/notes/b.txt: [Errno 5] Input/output error" }],
      ],
      askAgent,
    );

    const asks = root.querySelectorAll<HTMLButtonElement>(".files-uploads .ask-agent-to-fix");
    // The panel's one failure button is its first, so primary.
    expect(Array.from(asks, (ask) => [ask.textContent, ask.dataset.variant])).toEqual([
      ["Ask an agent to fix this", "primary"],
    ]);
    asks[0].click();

    const [task, delivery] = askAgent.mock.calls[0];
    expect(task).toMatch(/^Imbue Studio showed the user this failure: 2 uploads failed\./);
    expect(task).toContain(
      "\"a.png\" couldn't be uploaded. You don't have permission to change things in this folder.\n" +
        "Tried to upload a.png into /home/\nHTTP 403",
    );
    expect(task).toContain(
      '"notes/b.txt" couldn\'t be uploaded. Try again.\nTried to upload notes/b.txt into /home/\nHTTP 500',
    );
    expect(delivery).toBeUndefined();
  });

  it("puts each failed upload's whole sentence behind See details on its row", async () => {
    const root = await uploaded(["a.png"], [[403, DENIED]]);

    const row = root.querySelector('.files-upload[data-status="failed"]');
    expect(row?.textContent).toContain("Failed — no permission");
    expect(row?.querySelector(".see-details pre")?.textContent).toContain(
      "\"a.png\" couldn't be uploaded. You don't have permission to change things in this folder.",
    );
  });

  it("offers to free up space, through the main chat, for a full disk", async () => {
    const askAgent = vi.fn(async (_text: string, _delivery?: AskDelivery): Promise<StartOutcome> => ({
      isOpened: true,
    }));
    const root = await uploaded(
      ["a.png", "b.png"],
      [
        [507, FULL],
        [403, DENIED],
      ],
      askAgent,
    );

    const asks = root.querySelectorAll(".files-uploads .ask-agent-to-fix");
    expect(Array.from(asks, (ask) => ask.textContent)).toEqual(["Ask an agent to free up space"]);
    (asks[0] as HTMLButtonElement).click();

    const [task, delivery] = askAgent.mock.calls[0];
    expect(task).toMatch(/\n\nFree up disk space[^\n]*$/);
    expect(delivery).toBe("main-chat");
  });

  it("offers no agent when every failed upload was only interrupted", async () => {
    const root = await uploaded(["a.png"], [[0, null]]);

    expect(root.querySelector('.files-upload[data-status="failed"]')?.textContent).toContain("Interrupted");
    expect(root.querySelector(".files-uploads .ask-agent-to-fix")).toBeNull();
  });
});
