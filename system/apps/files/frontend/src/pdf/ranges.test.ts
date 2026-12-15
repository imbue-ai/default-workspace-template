import { describe, expect, it, vi } from "vitest";

import { ServerError } from "../models/server";
import { RANGE_CHUNK_BYTES } from "./protocol";
import { contentRangeLength, openRanged, readRange } from "./ranges";

function bytes(...values: number[]): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(values);
}

function answer(
  status: number,
  body: Uint8Array<ArrayBuffer> | string,
  headers: Record<string, string> = {},
): Response {
  return new Response(status === 304 ? null : body, { status, headers });
}

/** A fetch that answers each call with the next of `answers`, and the requests it was sent. */
function fetchAnswering(...answers: Response[]) {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => {
    const next = answers.shift();
    if (next === undefined) throw new Error("asked once too often");
    return next;
  });
  const headersOf = (call: number) => new Headers(fetch.mock.calls[call][1]?.headers);
  return { fetch, headersOf };
}

describe("the length a ranged answer gives", () => {
  it("is the total after the slash", () => {
    expect(contentRangeLength("bytes 0-65535/1234567")).toBe(1234567);
    expect(contentRangeLength("bytes */0")).toBe(0);
  });

  it("is unknown when the answer does not say it", () => {
    expect(contentRangeLength("bytes 0-1/*")).toBeNull();
    expect(contentRangeLength("items 0-1/2")).toBeNull();
    expect(contentRangeLength(null)).toBeNull();
  });
});

describe("opening a PDF", () => {
  it("reads its first range and takes its length from the answer", async () => {
    const { fetch, headersOf } = fetchAnswering(
      answer(206, bytes(1, 2, 3), { "Content-Range": "bytes 0-2/1000000", ETag: '"v1"' }),
    );
    const opening = await openRanged("/a.pdf", fetch);
    expect(opening.length).toBe(1000000);
    expect(opening.initial).toEqual(bytes(1, 2, 3));
    expect(opening.validator).toBe('"v1"');
    expect(fetch.mock.calls[0][0]).toBe("/a.pdf");
    expect(headersOf(0).get("Range")).toBe(`bytes=0-${RANGE_CHUNK_BYTES - 1}`);
  });

  it("keeps the whole file when the server sends it all", async () => {
    const { fetch } = fetchAnswering(
      answer(200, bytes(9, 8, 7, 6), { "Last-Modified": "Mon, 30 Nov 2026 10:00:00 GMT" }),
    );
    const opening = await openRanged("/a.pdf", fetch);
    expect(opening.length).toBe(4);
    expect(opening.initial).toEqual(bytes(9, 8, 7, 6));
    expect(opening.validator).toBe("Mon, 30 Nov 2026 10:00:00 GMT");
  });

  it("reads an empty file as one with no bytes", async () => {
    const { fetch } = fetchAnswering(answer(416, "", { "Content-Range": "bytes */0" }));
    const opening = await openRanged("/empty.pdf", fetch);
    expect(opening.length).toBe(0);
    expect(opening.initial).toEqual(bytes());
  });

  it("fails in the server's words", async () => {
    const { fetch } = fetchAnswering(answer(404, "There's nothing at /a.pdf."));
    await expect(openRanged("/a.pdf", fetch)).rejects.toThrow(
      new ServerError("Couldn't read /a.pdf: There's nothing at /a.pdf.", 404),
    );
  });

  it("fails in the sentence a refusal the server answers as JSON gives for people", async () => {
    const refusal = {
      detail: "GET /a.pdf: [Errno 13] Permission denied",
      user_facing_message: "You don't have permission to open this.",
      kind: "permission_denied",
    };
    const { fetch } = fetchAnswering(answer(403, JSON.stringify(refusal), { "Content-Type": "application/json" }));
    await expect(openRanged("/a.pdf", fetch)).rejects.toThrow(
      new ServerError("Couldn't read /a.pdf: You don't have permission to open this.", 403),
    );
  });

  it("fails on a range that does not start at the file's start", async () => {
    const { fetch } = fetchAnswering(answer(206, bytes(1), { "Content-Range": "bytes 5-5/10" }));
    await expect(openRanged("/a.pdf", fetch)).rejects.toThrow(ServerError);
  });
});

describe("reading a later range", () => {
  it("asks for exactly those bytes, of the version first opened", async () => {
    const { fetch, headersOf } = fetchAnswering(
      answer(206, bytes(4, 5), { "Content-Range": "bytes 65536-65537/100000" }),
    );
    const read = await readRange("/a.pdf", 65536, 65538, '"v1"', fetch);
    expect(read).toEqual(bytes(4, 5));
    expect(headersOf(0).get("Range")).toBe("bytes=65536-65537");
    expect(headersOf(0).get("If-Range")).toBe('"v1"');
  });

  it("asks without a version when the first answer named none", async () => {
    const { fetch, headersOf } = fetchAnswering(answer(206, bytes(4), { "Content-Range": "bytes 1-1/2" }));
    await readRange("/a.pdf", 1, 2, null, fetch);
    expect(headersOf(0).has("If-Range")).toBe(false);
  });

  it("fails when the file changed since it was opened", async () => {
    const { fetch } = fetchAnswering(answer(200, bytes(1, 2, 3, 4)));
    await expect(readRange("/a.pdf", 1, 2, '"v1"', fetch)).rejects.toThrow(/changed/);
  });

  it("fails on bytes from somewhere else in the file", async () => {
    const { fetch } = fetchAnswering(answer(206, bytes(4, 5), { "Content-Range": "bytes 0-1/100000" }));
    await expect(readRange("/a.pdf", 65536, 65538, null, fetch)).rejects.toThrow(ServerError);
  });
});
