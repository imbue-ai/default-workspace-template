import { describe, expect, it, vi } from "vitest";
import { pageWorkerTransport } from "./engineTransport";
import type { PageDictationOptions } from "./support";
import type { EngineWorkerPort } from "./workerClient";

const OPTIONS: PageDictationOptions = { engineId: "moonshine-base", assetBase: "https://chat.test/assets/voice/" };

function fakePort(): EngineWorkerPort {
  return { postMessage: () => undefined, onmessage: null };
}

describe("the page's own worker as a transport", () => {
  it("opens the page's port, shares what the browser shares, and costs what the page's own store lacks", async () => {
    const port = fakePort();
    const openPort = vi.fn(() => port);
    const probeDownload = vi.fn(async () => ({ isDownloaded: false, totalBytes: 66_910_619 }));
    const transport = pageWorkerTransport({ isShared: true, probeDownload, openPort });
    expect(transport.kind).toBe("page-worker");
    expect(transport.isShared).toBe(true);
    // Only the worker can say what it holds.
    expect(transport.isLoaded).toBeNull();
    expect(transport.openPort("moonshine-base")).toBe(port);
    expect(openPort).toHaveBeenCalledWith("moonshine-base");
    // A load in the page is always told of first, downloaded or not.
    expect(await transport.probe(OPTIONS)).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    expect(probeDownload).toHaveBeenCalledWith(OPTIONS);
    expect(pageWorkerTransport({ isShared: false, probeDownload, openPort }).isShared).toBe(false);
  });
});
