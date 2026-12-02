import { describe, expect, it, vi } from "vitest";
import { chooseEngineTransport, pageWorkerTransport } from "./engineTransport";
import type { EngineTransport } from "./engineTransport";
import type { PageDictationOptions } from "./support";
import { fakeStudioService } from "./testing/studioService";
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
    // Only the worker can say what it holds, so there is nothing to ask without connecting to it.
    expect(transport.askIsLoaded).toBeNull();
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
  it("is the page's own worker at once where no app can be reached, or the app does not offer its service", () => {
    const own = pageWorker();
    const engineIdentity = vi.fn(() => IDENTITY);
    expect(chooseEngineTransport("moonshine-base", { studio: null, pageWorker: own, engineIdentity })).toBe(own);
    const unoffered = fakeStudioService(() => false);
    expect(
      chooseEngineTransport("moonshine-base", { studio: unoffered.access, pageWorker: own, engineIdentity }),
    ).toBe(own);
    expect(unoffered.describes).toEqual([]);
    expect(engineIdentity).not.toHaveBeenCalled();
  });

  it("waits for the page to be told whether the app offers its service, and asks it only on a yes", async () => {
    const own = pageWorker();
    let tell: (isOffered: boolean) => void = () => undefined;
    const told = new Promise<boolean>((resolve) => {
      tell = resolve;
    });
    const studio = fakeStudioService(() => told);
    const chosen = chooseEngineTransport("moonshine-base", {
      studio: studio.access,
      pageWorker: own,
      engineIdentity: () => IDENTITY,
    });
    await Promise.resolve();
    expect(studio.describes).toEqual([]);
    tell(true);
    await vi.waitFor(() => expect(studio.describes.length).toBe(1));
    studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    expect((await chosen).kind).toBe("studio");

    const declined = fakeStudioService(() => Promise.resolve(false));
    const declinedChoice = chooseEngineTransport("moonshine-base", {
      studio: declined.access,
      pageWorker: own,
      engineIdentity: () => IDENTITY,
    });
    expect(await declinedChoice).toBe(own);
    expect(declined.describes).toEqual([]);
  });

  it("is the app's service where the app offers it: asked once, with the engine as the registry pins it", async () => {
    const studio = fakeStudioService();
    const chosen = chooseEngineTransport("moonshine-base", {
      studio: studio.access,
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
    // Choosing starts nothing; only a port connects.
    expect(studio.connects).toEqual([]);
    const port = transport.openPort("moonshine-base");
    await Promise.resolve();
    await Promise.resolve();
    expect(studio.connects.length).toBe(1);
    expect(studio.connection().request).toEqual({ protocol: 1, engine: IDENTITY });
    port.close?.();
  });

  it("is the page's own worker on any answer but an offer of the protocol it speaks, whole", async () => {
    const answers: unknown[] = [
      { offered: false, reason: "shared_workspace" },
      { offered: true, protocol: 2, isLoaded: false, downloadBytes: 0 },
      { offered: true, isLoaded: false, downloadBytes: 0 },
      { offered: true, protocol: 1, downloadBytes: 0 },
      { offered: true, protocol: 1, isLoaded: "no", downloadBytes: 0 },
      { offered: true, protocol: 1, isLoaded: false },
      { offered: true, protocol: 1, isLoaded: false, downloadBytes: -1 },
      { offered: true, protocol: 1, isLoaded: false, downloadBytes: Number.NaN },
      { offered: "yes", protocol: 1, isLoaded: false, downloadBytes: 0 },
      {},
      null,
      undefined,
      "offered",
    ];
    for (const answer of answers) {
      const studio = fakeStudioService();
      const own = pageWorker();
      const chosen = chooseEngineTransport("moonshine-base", {
        studio: studio.access,
        pageWorker: own,
        engineIdentity: () => IDENTITY,
      });
      studio.describes[0].answer(answer);
      expect(await chosen, JSON.stringify(answer)).toBe(own);
    }
  });

  it("is the page's own worker when the app cannot be asked, or the engine cannot be named to it", async () => {
    const own = pageWorker();
    const studio = fakeStudioService();
    const unsendable = {
      ...studio.access,
      channel: {
        ...studio.channel,
        send: () => {
          throw new Error("no such channel");
        },
      },
    };
    expect(
      await chooseEngineTransport("moonshine-base", {
        studio: unsendable,
        pageWorker: own,
        engineIdentity: () => IDENTITY,
      }),
    ).toBe(own);

    const unnamed = fakeStudioService();
    const unnameable = chooseEngineTransport("an-engine-no-registry-has", {
      studio: unnamed.access,
      pageWorker: own,
      engineIdentity: () => {
        throw new Error("no engine is registered");
      },
    });
    expect(await unnameable).toBe(own);
    expect(unnamed.describes).toEqual([]);
  });

  it("stops waiting for the app's answer after five seconds, and a late answer changes nothing", async () => {
    vi.useFakeTimers();
    try {
      const studio = fakeStudioService();
      const own = pageWorker();
      let chosen: EngineTransport | null = null;
      void Promise.resolve(
        chooseEngineTransport("moonshine-base", {
          studio: studio.access,
          pageWorker: own,
          engineIdentity: () => IDENTITY,
        }),
      ).then((transport) => {
        chosen = transport;
      });
      await vi.advanceTimersByTimeAsync(4999);
      expect(chosen).toBeNull();
      await vi.advanceTimersByTimeAsync(1);
      expect(chosen).toBe(own);
      studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: true, downloadBytes: 0 });
      await vi.advanceTimersByTimeAsync(0);
      expect(chosen).toBe(own);

      // An app too busy to answer at once is still the page's for the asking: the choice is for the page's life.
      const busy = fakeStudioService();
      const waitedFor = chooseEngineTransport("moonshine-base", {
        studio: busy.access,
        pageWorker: own,
        engineIdentity: () => IDENTITY,
      });
      await vi.advanceTimersByTimeAsync(4000);
      busy.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
      expect((await waitedFor).kind).toBe("studio");

      // An answer in time leaves no timer behind.
      const prompt = fakeStudioService();
      const answered = chooseEngineTransport("moonshine-base", {
        studio: prompt.access,
        pageWorker: own,
        engineIdentity: () => IDENTITY,
      });
      prompt.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
      expect((await answered).kind).toBe("studio");
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("an app's service as a transport", () => {
  /** The service, chosen on the app's offer; what the app says of itself after that is the test's to set. */
  async function chosenService() {
    const studio = fakeStudioService();
    const chosen = chooseEngineTransport("moonshine-base", {
      studio: studio.access,
      pageWorker: pageWorker(),
      engineIdentity: () => IDENTITY,
    });
    studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 66_910_619 });
    return { studio, transport: await chosen };
  }

  it("asks the app afresh, each time it is asked, what a load would cost and whether the engine is loaded", async () => {
    const { studio, transport } = await chosenService();
    // The app has the engine's files still to fetch.
    studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 66_910_619 });
    expect(await transport.probe(OPTIONS)).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    expect(await transport.askIsLoaded?.()).toBe(false);
    // It has since fetched them for another page, and loaded its engine.
    studio.describeAs({ offered: true, protocol: 1, isLoaded: true, downloadBytes: 0 });
    expect(await transport.probe(OPTIONS)).toEqual({ isDownloaded: true, totalBytes: 0, isAtHand: true });
    expect(await transport.askIsLoaded?.()).toBe(true);
    // And then let the engine go.
    studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    expect(await transport.askIsLoaded?.()).toBe(false);
    expect(studio.describes.map((asked) => asked.request)).toEqual(Array(6).fill({ protocol: 1, engine: IDENTITY }));
    // Asking starts nothing.
    expect(studio.connects).toEqual([]);
  });

  it("takes a later refusal or silence for nothing known and nothing loaded, for that ask alone", async () => {
    vi.useFakeTimers();
    try {
      const { studio, transport } = await chosenService();
      studio.describeAs({ offered: false, reason: "service_failed" });
      expect(await transport.probe(OPTIONS)).toBeNull();
      expect(await transport.askIsLoaded?.()).toBe(false);

      studio.describeByHand();
      let unanswered: unknown = "still asking";
      void transport.askIsLoaded?.().then((isLoaded) => {
        unanswered = isLoaded;
      });
      await vi.advanceTimersByTimeAsync(4999);
      expect(unanswered).toBe("still asking");
      await vi.advanceTimersByTimeAsync(1);
      expect(unanswered).toBe(false);

      // The next ask is a new one, and the transport is the app's service still.
      studio.describeAs({ offered: true, protocol: 1, isLoaded: true, downloadBytes: 0 });
      expect(await transport.askIsLoaded?.()).toBe(true);
      expect(await transport.probe(OPTIONS)).toEqual({ isDownloaded: true, totalBytes: 0, isAtHand: true });
      expect(transport.kind).toBe("studio");
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
});
