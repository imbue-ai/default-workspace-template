import { describe, expect, it, vi } from "vitest";

import { MAX_PICTURE_BYTES } from "./pictures";
import type { PageMessage } from "./protocol";
import { MarkdownSession, type MarkdownSessionOptions } from "./session";

const THEME = { "--color-content": "#202020", "--color-surface-primary-bold": "#2f6b4f" };

/** A Files server holding one picture, at /home/user/workspace/notes/charts/q4.png. */
function serverFetch() {
  return vi.fn(async (url: string) =>
    url === "/home/user/workspace/notes/charts/q4.png"
      ? new Response(Uint8Array.of(1, 2, 3), { headers: { "Content-Type": "image/png" } })
      : new Response("There's nothing here.", { status: 404 }),
  );
}

function sessionOver(options: Partial<MarkdownSessionOptions> = {}) {
  const sent: PageMessage[] = [];
  const transfers: Transferable[][] = [];
  const followLink = vi.fn();
  const onChange = vi.fn();
  const session = new MarkdownSession({
    path: "/home/user/workspace/notes/plan.md",
    text: "# Plan\n",
    origin: "http://files.localhost:8300",
    fragment: "",
    send: (message, transfer = []) => {
      sent.push(message);
      transfers.push(transfer);
    },
    theme: () => THEME,
    fetch: serverFetch(),
    followLink,
    onChange,
    ...options,
  });
  return { session, sent, transfers, followLink, onChange };
}

describe("a markdown file's session with its frame", () => {
  it("sends the viewer the page's look, then the file's text and the fragment the page's address ends in", async () => {
    const { session, sent } = sessionOver({ fragment: "setup" });
    await session.receive({ type: "ready" });
    expect(sent).toEqual([
      { type: "theme", values: THEME },
      { type: "render", text: "# Plan\n", fragment: "setup" },
    ]);
  });

  it("is loading until the viewer says the document is drawn", async () => {
    const { session, onChange } = sessionOver();
    expect(session.state).toEqual({ status: "loading" });
    await session.receive({ type: "shown" });
    expect(session.state).toEqual({ status: "shown" });
    expect(onChange).toHaveBeenCalled();
  });

  it("sends a change of the page's look once the viewer is listening, and not before", async () => {
    const { session, sent } = sessionOver();
    session.themeChanged({ "--color-content": "#eeeeee" });
    expect(sent).toEqual([]);
    await session.receive({ type: "ready" });
    session.themeChanged({ "--color-content": "#eeeeee" });
    expect(sent[sent.length - 1]).toEqual({ type: "theme", values: { "--color-content": "#eeeeee" } });
  });

  it("says why it cannot show the file: the viewer would not load, could not draw it, or its frame left", async () => {
    const unloadable = sessionOver();
    unloadable.session.codeFailed(new Error("Couldn't load it: gone"));
    expect(unloadable.session.state).toEqual({ status: "failed", message: "Couldn't load it: gone" });

    const undrawable = sessionOver();
    await undrawable.session.receive({ type: "failed" });
    expect(undrawable.session.state).toMatchObject({ status: "failed" });

    const left = sessionOver();
    left.session.frameLeft();
    expect(left.session.state).toMatchObject({ status: "failed" });
    await left.session.receive({ type: "shown" });
    expect(left.session.state).toMatchObject({ status: "failed" });
  });

  it("opens a file a link leads to at its view page, by the link rule, in a new window when asked", async () => {
    const { session, followLink } = sessionOver();
    await session.receive({ type: "link", href: "../my notes.md#next-steps", isNewWindow: false });
    await session.receive({ type: "link", href: "archive/", isNewWindow: true });
    expect(followLink.mock.calls).toEqual([
      ["/home/user/workspace/my%20notes.md?view#next-steps", false],
      ["/home/user/workspace/notes/archive/?view", true],
    ]);
  });

  it("follows a link to the web or another app's scheme by the link rule", async () => {
    const { session, followLink } = sessionOver();
    await session.receive({ type: "link", href: "https://example.com/docs", isNewWindow: false });
    await session.receive({ type: "link", href: "slack://open", isNewWindow: true });
    expect(followLink.mock.calls).toEqual([
      ["https://example.com/docs", false],
      ["slack://open", true],
    ]);
  });

  it("answers a picture of the workspace with its bytes, handed over rather than copied", async () => {
    const { session, sent, transfers } = sessionOver();
    await session.receive({ type: "ready" });
    await session.receive({ type: "picture", id: 7, source: "charts/q4.png" });
    const answer = sent[sent.length - 1];
    if (answer.type !== "picture-data") throw new Error(`sent ${answer.type}`);
    expect(answer.id).toBe(7);
    expect(new Uint8Array(answer.bytes)).toEqual(Uint8Array.of(1, 2, 3));
    expect(answer.mediaType).toBe("image/png");
    expect(transfers[transfers.length - 1]).toEqual([answer.bytes]);
  });

  it("refuses a picture from the web without reading it, one that leads nowhere, and one that isn't there", async () => {
    const fetch = serverFetch();
    const { session, sent } = sessionOver({ fetch });
    await session.receive({ type: "ready" });
    await session.receive({ type: "picture", id: 1, source: "https://example.com/q4.png" });
    await session.receive({ type: "picture", id: 2, source: "javascript:alert(1)" });
    expect(fetch).not.toHaveBeenCalled();
    await session.receive({ type: "picture", id: 3, source: "charts/gone.png" });
    expect(sent.slice(2)).toEqual([
      { type: "picture-refused", id: 1, refusal: "elsewhere" },
      { type: "picture-refused", id: 2, refusal: "unreadable" },
      { type: "picture-refused", id: 3, refusal: "missing" },
    ]);
  });

  it("reads at most four pictures at once, starting them in the order they were asked for", async () => {
    let reading = 0;
    let most = 0;
    const read: string[] = [];
    const fetch = vi.fn(async (url: string) => {
      reading += 1;
      most = Math.max(most, reading);
      read.push(url);
      await new Promise((resolve) => setTimeout(resolve, 5));
      reading -= 1;
      return new Response(Uint8Array.of(1), { headers: { "Content-Type": "image/png" } });
    });
    const { session, sent } = sessionOver({ fetch });
    await session.receive({ type: "ready" });
    const ids = [1, 2, 3, 4, 5, 6];
    await Promise.all(ids.map((id) => session.receive({ type: "picture", id, source: `charts/${id}.png` })));
    expect(most).toBe(4);
    expect(read).toEqual(ids.map((id) => `/home/user/workspace/notes/charts/${id}.png`));
    const answered = sent.slice(2).map((message) => (message.type === "picture-data" ? message.id : null));
    expect([...answered].sort()).toEqual(ids);
  });

  it("holds back no picture for one that never comes, and gives up on that one at its deadline", async () => {
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/stalled.png")) {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        });
      }
      return new Response(Uint8Array.of(1), { headers: { "Content-Type": "image/png" } });
    });
    const { session, sent } = sessionOver({ fetch, pictureDeadlineMs: 50 });
    await session.receive({ type: "ready" });
    const stalled = session.receive({ type: "picture", id: 1, source: "charts/stalled.png" });
    await session.receive({ type: "picture", id: 2, source: "charts/a.png" });
    await session.receive({ type: "picture", id: 3, source: "charts/b.png" });
    expect(sent.slice(2).map((message) => message.type === "picture-data" && message.id)).toEqual([2, 3]);
    await stalled;
    expect(sent[sent.length - 1]).toEqual({ type: "picture-refused", id: 1, refusal: "unreadable" });
  });

  it("counts a picture refused as too large as the most of it the page may have read", async () => {
    const fetch = vi.fn(
      async () => new Response(Uint8Array.of(1), { headers: { "Content-Length": String(MAX_PICTURE_BYTES + 1) } }),
    );
    const { session, sent } = sessionOver({ fetch, pictureBudget: MAX_PICTURE_BYTES });
    await session.receive({ type: "ready" });
    await session.receive({ type: "picture", id: 1, source: "charts/huge.png" });
    await session.receive({ type: "picture", id: 2, source: "charts/next.png" });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(sent.slice(2)).toEqual([
      { type: "picture-refused", id: 1, refusal: "too-large" },
      { type: "picture-refused", id: 2, refusal: "too-many" },
    ]);
  });

  it("hands over no more of a document's pictures once their bytes pass its budget, reading none past it", async () => {
    const fetch = vi.fn(async () => new Response(new Uint8Array(600), { headers: { "Content-Type": "image/png" } }));
    const { session, sent } = sessionOver({ fetch, pictureBudget: 1000 });
    await session.receive({ type: "ready" });
    for (const id of [1, 2, 3]) await session.receive({ type: "picture", id, source: `charts/${id}.png` });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(sent.slice(2)).toEqual([
      expect.objectContaining({ type: "picture-data", id: 1 }),
      expect.objectContaining({ type: "picture-data", id: 2 }),
      { type: "picture-refused", id: 3, refusal: "too-many" },
    ]);
  });

  it("reads no picture before the viewer has the document", async () => {
    const fetch = serverFetch();
    const { session, sent } = sessionOver({ fetch });
    await session.receive({ type: "picture", id: 1, source: "charts/q4.png" });
    expect(fetch).not.toHaveBeenCalled();
    expect(sent).toEqual([]);
  });

  it("follows no link that leads nowhere", async () => {
    const { session, followLink } = sessionOver();
    await session.receive({ type: "link", href: "javascript:alert(1)", isNewWindow: false });
    await session.receive({ type: "link", href: "/__files/api/connections", isNewWindow: false });
    expect(followLink).not.toHaveBeenCalled();
  });
});
