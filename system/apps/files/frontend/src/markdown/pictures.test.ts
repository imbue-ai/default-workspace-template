import { describe, expect, it, vi } from "vitest";

import { MAX_PICTURE_BYTES, readPicture as readPictureBy } from "./pictures";

const PNG = Uint8Array.of(0x89, 0x50, 0x4e, 0x47);

/** Read a picture with no deadline to speak of. */
function readPicture(path: string, fetch: Parameters<typeof readPictureBy>[1]) {
  return readPictureBy(path, fetch, new AbortController().signal);
}

/** A Files server holding one PNG at /home/user/chart.png, which answers anything else with a 404. */
function serverFetch(answer?: (url: string) => Response) {
  return vi.fn(async (url: string) => {
    if (answer !== undefined) return answer(url);
    if (url !== "/home/user/chart.png") return new Response("There's nothing here.", { status: 404 });
    return new Response(PNG, { headers: { "Content-Type": "image/png", "Content-Length": String(PNG.length) } });
  });
}

/** A response whose body streams `chunks` chunks of `size` bytes, saying no length. */
function streamed(chunks: number, size: number): Response {
  let sent = 0;
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (sent === chunks) controller.close();
      else {
        sent += 1;
        controller.enqueue(new Uint8Array(size));
      }
    },
  });
  return new Response(body, { headers: { "Content-Type": "image/png" } });
}

describe("reading a picture a markdown file shows", () => {
  it("reads a picture of the workspace, with the kind of picture the server says it is", async () => {
    const fetch = serverFetch();
    const answer = await readPicture("/home/user/chart.png", fetch);
    expect(fetch).toHaveBeenCalledWith("/home/user/chart.png", { signal: expect.any(AbortSignal) });
    if (!("bytes" in answer)) throw new Error(`refused: ${answer.refusal}`);
    expect(new Uint8Array(answer.bytes)).toEqual(PNG);
    expect(answer.mediaType).toBe("image/png");
  });

  it("reads no path that would leave the Files origin", async () => {
    const fetch = serverFetch();
    expect(await readPicture("//other-host.example/chart.png", fetch)).toEqual({ refusal: "unreadable" });
    expect(await readPicture("chart.png", fetch)).toEqual({ refusal: "unreadable" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("reads none of a file that is not a picture by its name", async () => {
    const fetch = serverFetch();
    expect(await readPicture("/home/user/.ssh/id_ed25519", fetch)).toEqual({ refusal: "not-a-picture" });
    expect(await readPicture("/home/user/charts/", fetch)).toEqual({ refusal: "not-a-picture" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("says a picture that isn't there is missing, and one the server will not give is unreadable", async () => {
    expect(await readPicture("/home/user/gone.png", serverFetch())).toEqual({ refusal: "missing" });
    const refusing = serverFetch(() => new Response("No.", { status: 403 }));
    expect(await readPicture("/home/user/chart.png", refusing)).toEqual({ refusal: "unreadable" });
    const failing = vi.fn(async () => Promise.reject(new TypeError("Failed to fetch")));
    expect(await readPicture("/home/user/chart.png", failing)).toEqual({ refusal: "unreadable" });
  });

  it("reads no picture past its limit, whether the server says its length or not", async () => {
    const declared = serverFetch(
      () => new Response(PNG, { headers: { "Content-Length": String(MAX_PICTURE_BYTES + 1) } }),
    );
    expect(await readPicture("/home/user/chart.png", declared)).toEqual({ refusal: "too-large" });
    const overflowing = serverFetch(() => streamed(MAX_PICTURE_BYTES / (1024 * 1024) + 1, 1024 * 1024));
    expect(await readPicture("/home/user/chart.png", overflowing)).toEqual({ refusal: "too-large" });
    const fitting = await readPicture(
      "/home/user/chart.png",
      serverFetch(() => streamed(2, 1024)),
    );
    expect("bytes" in fitting && fitting.bytes.byteLength).toBe(2048);
  });

  it("gives up on a picture that does not come by its deadline, whether its answer or its body stalls", async () => {
    const unanswered = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
        }),
    );
    expect(await readPictureBy("/home/user/chart.png", unanswered, AbortSignal.timeout(20))).toEqual({
      refusal: "unreadable",
    });
    const stalling = vi.fn(async () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(PNG);
        },
      });
      return new Response(body, { headers: { "Content-Type": "image/png" } });
    });
    expect(await readPictureBy("/home/user/chart.png", stalling, AbortSignal.timeout(20))).toEqual({
      refusal: "unreadable",
    });
  });

  it("names no kind of picture the server does not say is one", async () => {
    const unlabelled = serverFetch(() => new Response(PNG, { headers: { "Content-Type": "text/html" } }));
    const answer = await readPicture("/home/user/chart.png", unlabelled);
    expect("bytes" in answer && answer.mediaType).toBe("");
  });
});
