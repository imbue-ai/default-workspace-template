import { describe, expect, it, vi } from "vitest";

import { RANGE_CHUNK_BYTES, type PageMessage } from "./protocol";
import { PdfSession } from "./session";

const FILE_LENGTH = 200_000;

/** A Files server holding one PDF of `FILE_LENGTH` bytes (each byte its offset, mod 256) at /docs/a.pdf, which
 *  answers ranges of it, and PDF.js's files under the build's assets, except those named `missing`. */
function serverFetch(fileLength = FILE_LENGTH) {
  const file = Uint8Array.from({ length: fileLength }, (_, at) => at % 256);
  return vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("/pdfjs/")) {
      return url.includes("missing") ? new Response("gone", { status: 404 }) : new Response(Uint8Array.of(7, 7, 7));
    }
    if (url !== "/docs/a.pdf") return new Response("There's nothing here.", { status: 404 });
    const range = /bytes=(\d+)-(\d+)/.exec(new Headers(init?.headers).get("Range") ?? "");
    if (range === null) return new Response(file, { headers: { ETag: '"v1"' } });
    const first = Number(range[1]);
    const last = Math.min(Number(range[2]), file.length - 1);
    return new Response(file.slice(first, last + 1), {
      status: 206,
      headers: { ETag: '"v1"', "Content-Range": `bytes ${first}-${last}/${file.length}` },
    });
  });
}

function sessionOver(fetch: ReturnType<typeof serverFetch>, path = "/docs/a.pdf") {
  const sent: { message: PageMessage; transfer: Transferable[] }[] = [];
  const followLink = vi.fn();
  const onChange = vi.fn();
  const session = new PdfSession({
    path,
    send: (message, transfer) => sent.push({ message, transfer }),
    loadWorkerCode: async () => "worker code",
    fetch,
    followLink,
    onChange,
  });
  return { session, sent, followLink, onChange };
}

describe("a PDF's session with its frame", () => {
  it("says in the server's words when the viewer's code could not be loaded", () => {
    const { session, onChange } = sessionOver(serverFetch());
    session.codeFailed(new Error("Couldn't load the PDF viewer: gone"));
    expect(session.state).toEqual({ status: "failed", reason: "read", message: "Couldn't load the PDF viewer: gone" });
    expect(onChange).toHaveBeenCalled();
  });

  it("opens the file with its first range, its length, and PDF.js's worker", async () => {
    const fetch = serverFetch();
    const { session, sent } = sessionOver(fetch);
    await session.receive({ type: "ready" });
    expect(new Headers(fetch.mock.calls[0][1]?.headers).get("Range")).toBe(`bytes=0-${RANGE_CHUNK_BYTES - 1}`);
    const [{ message, transfer }] = sent;
    if (message.type !== "open") throw new Error(`sent ${message.type}`);
    expect(message.worker).toBe("worker code");
    expect(message.length).toBe(FILE_LENGTH);
    expect(new Uint8Array(message.initial).slice(0, 3)).toEqual(Uint8Array.of(0, 1, 2));
    expect(message.initial.byteLength).toBe(RANGE_CHUNK_BYTES);
    expect(transfer).toEqual([message.initial]);
  });

  it("answers a range of the file with its bytes, of the version it opened", async () => {
    const fetch = serverFetch();
    const { session, sent } = sessionOver(fetch);
    await session.receive({ type: "ready" });
    await session.receive({ type: "range", begin: 65536, end: 131072 });
    const headers = new Headers(fetch.mock.calls[1][1]?.headers);
    expect(headers.get("Range")).toBe("bytes=65536-131071");
    expect(headers.get("If-Range")).toBe('"v1"');
    const { message } = sent[1];
    if (message.type !== "range-data") throw new Error(`sent ${message.type}`);
    expect(message.begin).toBe(65536);
    expect(new Uint8Array(message.bytes).slice(0, 2)).toEqual(Uint8Array.of(0, 1));
    expect(message.bytes.byteLength).toBe(65536);
  });

  it("reads no range before the file is open, nor one past its end", async () => {
    const fetch = serverFetch();
    const { session, sent } = sessionOver(fetch);
    await session.receive({ type: "range", begin: 0, end: 10 });
    expect(fetch).not.toHaveBeenCalled();
    await session.receive({ type: "ready" });
    await session.receive({ type: "range", begin: FILE_LENGTH - 10, end: FILE_LENGTH + 1 });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(sent).toHaveLength(1);
  });

  it("answers PDF.js's request for one of its files from the build, and with nothing for one it cannot read", async () => {
    const fetch = serverFetch();
    const { session, sent } = sessionOver(fetch);
    await session.receive({ type: "asset", id: 4, kind: "standardFontDataUrl", filename: "FoxitSerif.pfb" });
    expect(fetch.mock.calls[0][0]).toMatch(/\/pdfjs\/standard_fonts\/FoxitSerif\.pfb$/);
    await session.receive({ type: "asset", id: 5, kind: "cMapUrl", filename: "missing.bcmap" });
    const answers = sent.map(({ message }) => message);
    expect(answers[0]).toMatchObject({ type: "asset-data", id: 4 });
    expect(answers[0].type === "asset-data" && new Uint8Array(answers[0].bytes ?? new ArrayBuffer(0))).toEqual(
      Uint8Array.of(7, 7, 7),
    );
    expect(answers[1]).toEqual({ type: "asset-data", id: 5, bytes: null });
  });

  it("says in the server's words when the file cannot be read", async () => {
    const { session, sent, onChange } = sessionOver(serverFetch(), "/docs/gone.pdf");
    await session.receive({ type: "ready" });
    expect(session.state).toEqual({
      status: "failed",
      reason: "read",
      message: "Couldn't read /docs/gone.pdf: There's nothing here.",
    });
    expect(sent).toEqual([]);
    expect(onChange).toHaveBeenCalled();
  });

  it("says a file changed under it once a later range is of another version", async () => {
    const fetch = serverFetch();
    const { session } = sessionOver(fetch);
    await session.receive({ type: "ready" });
    fetch.mockResolvedValueOnce(new Response(new Uint8Array(10)));
    await session.receive({ type: "range", begin: 65536, end: 131072 });
    expect(session.state).toMatchObject({ status: "failed", reason: "read" });
    expect(session.state.status === "failed" && session.state.reason === "read" && session.state.message).toMatch(
      /changed/,
    );
  });

  it("follows the document's state and its zoom, and steers the frame only once it is open", async () => {
    const { session, sent } = sessionOver(serverFetch());
    session.goToPage(2);
    session.zoom("in");
    expect(sent).toEqual([]);
    await session.receive({ type: "view", pageCount: 3, page: 1, scale: 1.08 });
    expect(session.state).toEqual({ status: "open", pageCount: 3, page: 1, scale: 1.08 });
    await session.receive({ type: "view", pageCount: 3, page: 2, scale: 1.5 });
    expect(session.state).toEqual({ status: "open", pageCount: 3, page: 2, scale: 1.5 });
    session.goToPage(9);
    session.zoom("page-width");
    expect(sent.map(({ message }) => message)).toEqual([
      { type: "page", page: 3 },
      { type: "zoom", zoom: "page-width" },
    ]);
  });

  it("takes the frame's word that the document cannot be opened, whatever it says after", async () => {
    const { session } = sessionOver(serverFetch());
    await session.receive({ type: "failed", reason: "password" });
    expect(session.state).toEqual({ status: "failed", reason: "password" });
    await session.receive({ type: "view", pageCount: 3, page: 1, scale: 1 });
    expect(session.state).toEqual({ status: "failed", reason: "password" });
  });

  it("follows a link out of the document by the workspace's link rule", async () => {
    const { session, followLink } = sessionOver(serverFetch());
    await session.receive({ type: "link", url: "https://example.com/", isNewWindow: true });
    expect(followLink).toHaveBeenCalledWith("https://example.com/", true);
  });
});
