import { describe, expect, it, vi } from "vitest";
import { chooseEngineTransport, pageWorkerTransport } from "./engineTransport";
import type { EngineTransport } from "./engineTransport";
import type { PageDictationOptions } from "./support";
import { fakeStudioBridge } from "./testing/studioBridge";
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

const IDENTITY = { id: "moonshine-base", repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" };

function pageWorker(): EngineTransport {
  return pageWorkerTransport({
    isShared: true,
    probeDownload: async () => ({ isDownloaded: false, totalBytes: 66_910_619 }),
    openPort: fakePort,
  });
}

describe("choosing a transport", () => {
  it("is the page's own worker at once where no app offers a bridge", () => {
    const own = pageWorker();
    const engineIdentity = vi.fn(() => IDENTITY);
    expect(chooseEngineTransport("moonshine-base", { bridge: null, pageWorker: own, engineIdentity })).toBe(own);
    expect(engineIdentity).not.toHaveBeenCalled();
  });

  it("is the app's service where the app offers it: asked once, with the engine as the registry pins it", async () => {
    const studio = fakeStudioBridge();
    const chosen = chooseEngineTransport("moonshine-base", {
      bridge: studio.bridge,
      pageWorker: pageWorker(),
      engineIdentity: () => IDENTITY,
    });
    expect(chosen).toBeInstanceOf(Promise);
    expect(studio.describes.length).toBe(1);
    expect(studio.describes[0].request).toEqual({ protocol: 1, engine: IDENTITY });
    studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: true, downloadBytes: 0 });
    const transport = await chosen;
    expect(transport.kind).toBe("studio");
    // One engine serves the whole app.
    expect(transport.isShared).toBe(true);
    expect(transport.isLoaded).toBe(true);
    expect(await transport.probe(OPTIONS)).toEqual({ isDownloaded: true, totalBytes: 0, isAtHand: true });
    // Asking what the service would cost starts nothing; only a port connects.
    expect(studio.connects).toEqual([]);
    transport.openPort("moonshine-base");
    await Promise.resolve();
    expect(studio.connects.length).toBe(1);
    expect(studio.connection().request).toEqual({ protocol: 1, engine: IDENTITY });
  });
});
