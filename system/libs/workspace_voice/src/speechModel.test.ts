import { QueryObserver, environmentManager, onlineManager } from "@tanstack/query-core";
import type { QueryClient } from "@tanstack/query-core";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { STUDIO_DESCRIBE_TIMEOUT_MS, chooseEngineTransport, pageWorkerTransport } from "./engineTransport";
import { NO_FILE_STORE } from "./fileStore";
import { TranscriptionScheduler } from "./scheduler";
import {
  createSpeechModels,
  createVoiceQueryClient,
  defaultSpeechModelsDeps,
  getSpeechModels,
  getVoiceQueryClient,
  offerStudioVoice,
} from "./speechModel";
import type { SpeechModel, SpeechModelChannel, SpeechModels } from "./speechModel";
import type { StudioVoiceChannel, StudioVoiceRequest } from "./studioVoice";
import type { PageDictationOptions } from "./support";
import { VOICE_TYPES, fakeStudioService } from "./testing/studioService";
import { EngineLoadError, EngineWorkerLostError, connectEngineWorker } from "./workerClient";
import type { EngineWorkerPort } from "./workerClient";
import { createWorkerHost } from "./workerHost";
import type { PageMessage, WorkerMessage } from "./workerProtocol";

const ENGINE_ID = "moonshine-base";
const OPTIONS: PageDictationOptions = { engineId: ENGINE_ID, assetBase: "https://chat.test/assets/voice/" };
const READY: WorkerMessage = { type: "ready", engineId: ENGINE_ID };
const LOADED: SpeechModel = { engineId: ENGINE_ID };

// TanStack takes a window-less realm for a server, where it never collects a query; these tests are a page's.
environmentManager.setIsServer(() => false);

/** The page's end of a port to the engine worker, which the test speaks for. */
class FakePort implements EngineWorkerPort {
  readonly sent: PageMessage[] = [];
  onmessage: ((event: MessageEvent<WorkerMessage>) => void) | null = null;
  onmessageerror: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  isClosed = false;
  postMessage(message: PageMessage): void {
    this.sent.push(message);
  }
  close(): void {
    this.isClosed = true;
  }
  say(message: WorkerMessage): void {
    this.onmessage?.({ data: message } as MessageEvent<WorkerMessage>);
  }
  /** The worker fails under the page, which takes it for lost. */
  crash(): void {
    this.onerror?.({ message: "the worker crashed" } as ErrorEvent);
  }
  loadsAsked(): number {
    return this.sent.filter((message) => message.type === "load").length;
  }
}

class FakeChannel implements SpeechModelChannel {
  readonly posted: unknown[] = [];
  onmessage: ((event: MessageEvent) => void) | null = null;
  postMessage(message: unknown): void {
    this.posted.push(message);
  }
  close(): void {}
  /** Another page of the workspace posts ``data``. */
  hear(data: unknown): void {
    this.onmessage?.({ data } as MessageEvent);
  }
}

/** A page's speech models over the real worker client, so a load settles and a loss is told in the order the
 *  page will see them; each connection is a port the test answers as the worker. */
function harness({ isShared = true, hasChannel = true }: { isShared?: boolean; hasChannel?: boolean } = {}) {
  const queryClient = createVoiceQueryClient();
  const ports: FakePort[] = [];
  const channel = new FakeChannel();
  const createChannel = vi.fn(() => (hasChannel ? channel : null));
  const pageWorker = pageWorkerTransport({
    isShared,
    probeDownload: async () => ({ isDownloaded: false, totalBytes: 66_910_619 }),
    openPort: () => {
      const port = new FakePort();
      ports.push(port);
      return port;
    },
  });
  let letGo: () => void = () => undefined;
  const models = createSpeechModels({
    queryClient,
    chooseTransport: () => pageWorker,
    pageWorker,
    studio: null,
    connect: connectEngineWorker,
    createChannel,
    whenPageGoes: (listener) => {
      letGo = listener;
    },
  });
  /** The newest connection's port. */
  const port = (): FakePort => ports[ports.length - 1];
  const loadState = () => queryClient.getQueryState<SpeechModel>(models.loadQueryOptions(OPTIONS).queryKey);
  const progress = () => queryClient.getQueryData(models.progressQueryKey(OPTIONS));
  /** The page is hidden for good, as when its frame is taken out of the document. */
  const pageGoes = (): void => letGo();
  return { queryClient, models, ports, port, channel, createChannel, loadState, progress, pageGoes };
}

/** A page an app embeds and offers its speech service to: the app's service is the test's to answer, and the
 *  page's own worker, which the page falls back to, is ports the test answers as before. */
function studioHarness({ isOffered = true }: { isOffered?: boolean } = {}) {
  const queryClient = createVoiceQueryClient();
  const studio = fakeStudioService(isOffered);
  const pagePorts: FakePort[] = [];
  const channel = new FakeChannel();
  const probeDownload = vi.fn(async () => ({ isDownloaded: false, totalBytes: 66_910_619 }));
  let letGo: () => void = () => undefined;
  const pageWorker = pageWorkerTransport({
    isShared: true,
    probeDownload,
    openPort: () => {
      const port = new FakePort();
      pagePorts.push(port);
      return port;
    },
  });
  const models = createSpeechModels({
    queryClient,
    chooseTransport: (engineId) =>
      chooseEngineTransport(engineId, {
        studio: studio.access,
        pageWorker,
        engineIdentity: (id) => ({ id, repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" }),
      }),
    pageWorker,
    studio: studio.access,
    connect: connectEngineWorker,
    createChannel: () => channel,
    whenPageGoes: (listener) => {
      letGo = listener;
    },
  });
  /** The page is hidden for good, as when its frame is taken out of the document. */
  const pageGoes = (): void => letGo();
  /** The app offers its service, to whatever the page has asked of it and to each thing it asks after. */
  const offer = async (answer: { isLoaded?: boolean; downloadBytes?: number } = {}): Promise<void> => {
    studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0, ...answer });
    await settled();
  };
  /** The page's newest port to its own worker. */
  const pagePort = (): FakePort => pagePorts[pagePorts.length - 1];
  const loadState = () => queryClient.getQueryState<SpeechModel>(models.loadQueryOptions(OPTIONS).queryKey);
  const progress = () => queryClient.getQueryData(models.progressQueryKey(OPTIONS));
  return {
    queryClient,
    models,
    studio,
    pagePorts,
    pagePort,
    channel,
    probeDownload,
    offer,
    loadState,
    progress,
    pageGoes,
  };
}

/** A surface's view of the engine's load: an observer that fetches nothing itself, and each state it was told. */
function observe(queryClient: QueryClient, models: SpeechModels) {
  const observer = new QueryObserver<SpeechModel, Error>(queryClient, {
    ...models.loadQueryOptions(OPTIONS),
    enabled: false,
  });
  const seen: string[] = [];
  observer.subscribe((result) => seen.push(`${result.status}/${result.fetchStatus}`));
  return { observer, seen };
}

async function settled(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

/** What a composer does as it mounts: asks what a load would cost, and then what the shared engine holds. */
async function mount(models: SpeechModels): Promise<void> {
  const probe = await models.probe(OPTIONS);
  await models.discover(OPTIONS, probe?.isDownloaded ?? false);
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  onlineManager.setOnline(true);
  offerStudioVoice(null);
});

describe("the page's speech models", () => {
  it("shows an observer the load a request runs: idle, then fetching, then the model", async () => {
    const { queryClient, models, ports, port } = harness();
    const { observer, seen } = observe(queryClient, models);
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });
    // Observing loads nothing, and connects to nothing.
    expect(ports).toEqual([]);
    const requested = models.request(OPTIONS);
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    expect(port().sent).toEqual([{ type: "load", engineId: ENGINE_ID, assetBase: OPTIONS.assetBase }]);
    port().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(observer.getCurrentResult()).toMatchObject({
      status: "success",
      fetchStatus: "idle",
      data: LOADED,
    });
    expect(seen[0]).toBe("pending/fetching");
    expect(seen[seen.length - 1]).toBe("success/idle");
  });

  it("runs one load however many ask, and answers a request after it from what is loaded", async () => {
    const { models, ports, port } = harness();
    const first = models.request(OPTIONS);
    const second = models.request({ ...OPTIONS });
    expect(port().loadsAsked()).toBe(1);
    port().say(READY);
    await expect(first).resolves.toEqual(LOADED);
    await expect(second).resolves.toEqual(LOADED);
    await expect(models.request(OPTIONS)).resolves.toEqual(LOADED);
    expect(ports.length).toBe(1);
    expect(port().loadsAsked()).toBe(1);
  });

  it("keeps an engine's load and its progress under keys of that engine's own", () => {
    const { models } = harness();
    expect(models.loadQueryOptions(OPTIONS).queryKey).toEqual(["speech-model", ENGINE_ID]);
    expect(models.progressQueryKey(OPTIONS)).toEqual(["speech-model-progress", ENGINE_ID]);
  });

  it("manages each engine's load apart, on a port of its own", async () => {
    const { queryClient, models, ports } = harness();
    const other: PageDictationOptions = { ...OPTIONS, engineId: "another-engine" };
    const requested = models.request(OPTIONS);
    ports[0].say(READY);
    await requested;
    expect(queryClient.getQueryState(models.loadQueryOptions(other).queryKey)).toBeUndefined();
    const requestedOther = models.request(other);
    expect(ports.length).toBe(2);
    expect(ports[1].sent).toEqual([{ type: "load", engineId: "another-engine", assetBase: OPTIONS.assetBase }]);
    expect(models.engine(other)).not.toBe(models.engine(OPTIONS));
    ports[1].say({ type: "ready", engineId: "another-engine" });
    await expect(requestedOther).resolves.toEqual({ engineId: "another-engine" });
    await expect(models.request(OPTIONS)).resolves.toEqual(LOADED);
  });

  it("rejects a request with why the load failed, leaves the load in error, and loads again when asked again", async () => {
    const { models, port, loadState } = harness();
    const failed = models.request(OPTIONS).catch((error: unknown) => error);
    port().say({
      type: "load-error",
      message: "config.json does not match its pinned SHA-256",
      filePath: "config.json",
    });
    const error = await failed;
    expect(error).toBeInstanceOf(EngineLoadError);
    expect((error as EngineLoadError).filePath).toBe("config.json");
    expect(loadState()).toMatchObject({ status: "error", fetchStatus: "idle" });
    expect(loadState()?.error).toBe(error);
    const retried = models.request(OPTIONS);
    expect(port().loadsAsked()).toBe(2);
    expect(loadState()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    port().say(READY);
    await expect(retried).resolves.toEqual(LOADED);
  });

  it("keeps the progress of the load the worker is running, until the load ends or the engine is let go", () => {
    const { models, port, progress } = harness();
    models.engine(OPTIONS);
    const ends: WorkerMessage[] = [READY, { type: "load-error", message: "no", filePath: null }, { type: "unloaded" }];
    for (const end of ends) {
      port().say({ type: "progress", loadedBytes: 10, totalBytes: 100 });
      expect(progress()).toEqual({ loadedBytes: 10, totalBytes: 100 });
      port().say(end);
      expect(progress()).toBeNull();
    }
  });

  it("learns the model is loaded from a ready it never asked for", async () => {
    const { queryClient, models, port } = harness();
    const { observer } = observe(queryClient, models);
    models.engine(OPTIONS);
    port().say(READY);
    expect(observer.getCurrentResult()).toMatchObject({
      status: "success",
      fetchStatus: "idle",
      data: LOADED,
    });
    await expect(models.request(OPTIONS)).resolves.toEqual(LOADED);
    expect(port().loadsAsked()).toBe(0);
  });

  it("takes the model for not loaded once the worker lets the engine go, and loads again on the port it has", async () => {
    const { queryClient, models, ports, port } = harness();
    const { observer } = observe(queryClient, models);
    const requested = models.request(OPTIONS);
    port().say(READY);
    await requested;
    port().say({ type: "unloaded" });
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });
    expect(observer.getCurrentResult().data).toBeUndefined();
    const again = models.request(OPTIONS);
    expect(ports.length).toBe(1);
    expect(port().loadsAsked()).toBe(2);
    port().say(READY);
    await expect(again).resolves.toEqual(LOADED);
  });

  it("keeps a load in flight when the worker lets another engine go to make room for it", async () => {
    const { models, port } = harness();
    const requested = models.request(OPTIONS);
    port().say({ type: "unloaded" });
    port().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("takes the model for not loaded when the worker is lost, and connects anew when next asked for its port", () => {
    const { queryClient, models, ports, port } = harness();
    const { observer } = observe(queryClient, models);
    const first = models.engine(OPTIONS);
    expect(models.engine(OPTIONS)).toBe(first);
    port().say(READY);
    expect(observer.getCurrentResult().status).toBe("success");
    port().crash();
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });
    expect(observer.getCurrentResult().data).toBeUndefined();
    expect(ports.length).toBe(1);
    const second = models.engine(OPTIONS);
    expect(second).not.toBe(first);
    expect(second.isDead).toBe(false);
    expect(ports.length).toBe(2);
  });

  it("rejects a request whose worker is lost mid-load with the loss, and loads on a new connection when asked again", async () => {
    const { models, ports, port, loadState, progress } = harness();
    const requested = models.request(OPTIONS).catch((error: unknown) => error);
    port().say({ type: "progress", loadedBytes: 10, totalBytes: 100 });
    port().crash();
    const error = await requested;
    expect(error).toBeInstanceOf(EngineWorkerLostError);
    expect(loadState()).toMatchObject({ status: "error", fetchStatus: "idle" });
    expect(loadState()?.error).toBe(error);
    expect(progress()).toBeNull();
    const retried = models.request(OPTIONS);
    expect(ports.length).toBe(2);
    expect(port().loadsAsked()).toBe(1);
    port().say(READY);
    await expect(retried).resolves.toEqual(LOADED);
  });

  it("takes a hello naming a loaded engine for the model being loaded, and a hello naming none for nothing", () => {
    const empty = harness();
    const { observer } = observe(empty.queryClient, empty.models);
    empty.models.engine(OPTIONS);
    empty.port().say({ type: "hello", loaded: null });
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });

    const holding = harness();
    holding.models.engine(OPTIONS);
    holding.port().say({ type: "hello", loaded: { engineId: ENGINE_ID } });
    expect(holding.loadState()).toMatchObject({ status: "success", data: LOADED });
  });
});

describe("discovering what the workspace's worker holds", () => {
  it("has nothing to find out where the worker is the page's own, or the model was never downloaded", async () => {
    const dedicated = harness({ isShared: false });
    await dedicated.models.discover(OPTIONS, true);
    expect(dedicated.ports).toEqual([]);
    expect(dedicated.createChannel).not.toHaveBeenCalled();

    const neverDownloaded = harness();
    await neverDownloaded.models.discover(OPTIONS, false);
    expect(neverDownloaded.ports).toEqual([]);
  });

  it("connects to a shared worker whose model is downloaded, and knows once the worker says what it holds", async () => {
    const { models, ports, port, loadState } = harness();
    let isKnown = false;
    const discovered = models.discover(OPTIONS, true).then(() => {
      isKnown = true;
    });
    await settled();
    expect(ports.length).toBe(1);
    // Finding out asks the worker to load nothing.
    expect(port().sent).toEqual([]);
    expect(isKnown).toBe(false);
    port().say({ type: "hello", loaded: { engineId: ENGINE_ID } });
    await discovered;
    expect(loadState()).toMatchObject({ status: "success", data: LOADED });
    // What the page has already heard it knows at once, on the connection it has.
    await models.discover(OPTIONS, true);
    expect(ports.length).toBe(1);
  });

  it("knows a shared worker holds nothing once it says so, or once it is lost", async () => {
    const empty = harness();
    const { observer } = observe(empty.queryClient, empty.models);
    const discovered = empty.models.discover(OPTIONS, true);
    empty.port().say({ type: "hello", loaded: null });
    await discovered;
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });

    const lost = harness();
    const unanswered = lost.models.discover(OPTIONS, true);
    lost.port().crash();
    await unanswered;
    expect(lost.loadState()?.data).toBeUndefined();
  });

  it("fails as a promise, not at the caller, when the worker cannot be connected to", async () => {
    const queryClient = createVoiceQueryClient();
    const pageWorker = pageWorkerTransport({
      isShared: true,
      probeDownload: async () => ({ isDownloaded: true, totalBytes: 66_910_619 }),
      openPort: () => {
        throw new Error("workers are blocked here");
      },
    });
    const models = createSpeechModels({
      queryClient,
      chooseTransport: () => pageWorker,
      pageWorker,
      studio: null,
      connect: connectEngineWorker,
      createChannel: () => null,
      whenPageGoes: () => undefined,
    });
    let discovered: Promise<void> | null = null;
    expect(() => {
      discovered = models.discover(OPTIONS, true);
    }).not.toThrow();
    await expect(discovered).rejects.toThrow("workers are blocked here");
    await expect(models.request(OPTIONS)).rejects.toThrow("workers are blocked here");
  });

  it("connects when another page asks for a model this page asked after, and so hears the worker load it", async () => {
    const { queryClient, models, ports, port, channel, progress } = harness();
    const { observer } = observe(queryClient, models);
    await models.discover(OPTIONS, false);
    expect(ports).toEqual([]);
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID });
    expect(ports.length).toBe(1);
    expect(port().sent).toEqual([]);
    port().say({ type: "hello", loaded: null });
    port().say({ type: "progress", loadedBytes: 40, totalBytes: 100 });
    expect(progress()).toEqual({ loadedBytes: 40, totalBytes: 100 });
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });
    port().say(READY);
    expect(observer.getCurrentResult()).toMatchObject({ status: "success", data: LOADED });
    // Connected already, the page has nothing to do when the model is asked for again.
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID });
    expect(ports.length).toBe(1);
  });

  it("connects to nothing for a model it never asked after, or for anything else said on the channel", async () => {
    const { models, ports, channel } = harness();
    await models.discover(OPTIONS, false);
    channel.hear({ type: "speech-model-requested", engineId: "another-engine" });
    channel.hear({ type: "speech-model-requested" });
    channel.hear({ type: "dictation-started", token: "another-page" });
    channel.hear("speech-model-requested");
    channel.hear(null);
    expect(ports).toEqual([]);
  });

  it("connects to nothing when the model was asked for of an engine this page is not on", async () => {
    const { models, ports, channel } = harness();
    await models.discover(OPTIONS, false);
    // A page an embedding app serves asked the app's engine, of which this page's own worker hears nothing.
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID, transport: "studio" });
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID, transport: "an engine yet to be made" });
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID, transport: 7 });
    expect(ports).toEqual([]);
    // Said with no engine's kind, as a page of any build says it of its own worker, it is this page's to hear.
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID });
    expect(ports.length).toBe(1);
  });

  it("tells the workspace's other pages a model is asked for, on one channel, only where the worker is shared", async () => {
    const shared = harness();
    await shared.models.discover(OPTIONS, false);
    const requested = shared.models.request(OPTIONS);
    expect(shared.channel.posted).toEqual([{ type: "speech-model-requested", engineId: ENGINE_ID }]);
    expect(shared.createChannel).toHaveBeenCalledTimes(1);
    shared.port().say(READY);
    await requested;

    const dedicated = harness({ isShared: false });
    const own = dedicated.models.request(OPTIONS);
    expect(dedicated.createChannel).not.toHaveBeenCalled();
    dedicated.port().say(READY);
    await expect(own).resolves.toEqual(LOADED);

    const withoutChannel = harness({ hasChannel: false });
    const quiet = withoutChannel.models.request(OPTIONS);
    withoutChannel.port().say(READY);
    await expect(quiet).resolves.toEqual(LOADED);
  });

  it("loads the model all the same when the workspace's other pages cannot be told, and says so once", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    try {
      const { models, port, createChannel } = harness();
      createChannel.mockImplementation(() => {
        throw new Error("no channel here");
      });
      const requested = models.request(OPTIONS);
      port().say(READY);
      await expect(requested).resolves.toEqual(LOADED);
      expect(warn).toHaveBeenCalledTimes(1);
      expect(warn).toHaveBeenCalledWith(expect.stringContaining("no channel here"));
    } finally {
      warn.mockRestore();
    }
  });
});

describe("what a load of the model would cost", () => {
  it("is what the page's own store lacks, where the engine runs in the page's worker", async () => {
    const { models, ports } = harness();
    expect(await models.probe(OPTIONS)).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    // Asking connects to nothing.
    expect(ports).toEqual([]);
  });

  it("is what the app says as it is asked, where the app serves the page, and nothing is started by asking", async () => {
    const { models, studio, pagePorts, offer } = studioHarness();
    const first = models.probe(OPTIONS);
    // An app that has the engine's files still to fetch says how much, and the load is told of as a download.
    await offer({ downloadBytes: 66_910_619 });
    expect(await first).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    // Once it has fetched them, for this page or another, a composer that mounts names no download.
    await offer({ downloadBytes: 0 });
    expect(await models.probe(OPTIONS)).toEqual({ isDownloaded: true, totalBytes: 0, isAtHand: true });
    expect(studio.connects).toEqual([]);
    expect(pagePorts).toEqual([]);
  });

  it("is not known when the app, asked again, tells nothing, and the page is the app's to serve all the same", async () => {
    const { models, studio, pagePorts, offer } = studioHarness();
    await offer({ isLoaded: true });
    await models.probe(OPTIONS);
    studio.describeAs({ offered: false, reason: "service_failed" });
    expect(await models.probe(OPTIONS)).toBeNull();
    // Nothing is loaded that the page knows of, so nothing is connected to.
    await mount(models);
    expect(studio.connects).toEqual([]);
    expect(pagePorts).toEqual([]);
    // Only a connection or a load that fails moves a page to its own worker: asked for, the model is the app's.
    const requested = models.request(OPTIONS);
    await settled();
    expect(studio.connects.length).toBe(1);
    expect(pagePorts).toEqual([]);
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("is the page's own worker's to say once the page has fallen back, though the app was the one asked", async () => {
    const { models, studio, pagePorts, offer } = studioHarness();
    await offer();
    await models.probe(OPTIONS);
    studio.describeByHand();
    const asked = models.probe(OPTIONS);
    await settled();
    void models.request(OPTIONS);
    await settled();
    studio.connection().refuse("service_failed");
    await settled();
    expect(pagePorts.length).toBe(1);
    // The app's answer, when it comes, is of an engine the page is no longer on.
    const lateAnswer = { offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 };
    studio.describes[studio.describes.length - 1].answer(lateAnswer);
    expect(await asked).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
  });
});

describe("a page the app's speech service serves", () => {
  it("connects to nothing as it opens, when the app says its engine is not loaded", async () => {
    const { models, studio, pagePorts, offer, loadState } = studioHarness();
    await offer({ isLoaded: false });
    await mount(models);
    // Connecting is what starts the app's service, and nobody has asked to dictate.
    expect(studio.connects).toEqual([]);
    expect(pagePorts).toEqual([]);
    expect(loadState()?.data).toBeUndefined();
  });

  it("connects as it opens when the app says its engine is loaded, and so finds the model loaded without a load", async () => {
    const { models, studio, pagePorts, offer, loadState } = studioHarness();
    await offer({ isLoaded: true });
    const mounted = mount(models);
    await settled();
    expect(studio.connects.length).toBe(1);
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "hello", loaded: { engineId: ENGINE_ID } });
    await mounted;
    expect(loadState()).toMatchObject({ status: "success", data: LOADED });
    expect(studio.connection().posted).toEqual([]);
    expect(pagePorts).toEqual([]);
  });

  it("connects to nothing when a composer mounts again after the app's engine has gone, loaded as it was at first", async () => {
    const { models, studio, offer, loadState } = studioHarness();
    await offer({ isLoaded: true });
    const mounted = mount(models);
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "hello", loaded: { engineId: ENGINE_ID } });
    await mounted;
    // The app's service ends, and the app says so of it from then on.
    studio.connection().close("service_exited");
    await offer({ isLoaded: false });
    expect(loadState()?.data).toBeUndefined();
    // Nobody has pressed anything: a composer that mounts starts nothing in the app.
    await mount(models);
    expect(studio.connects.length).toBe(1);
  });

  it("leaves a page that fell back while the app was being asked to the load in its own worker", async () => {
    const { models, studio, pagePorts, offer } = studioHarness();
    await offer();
    await models.probe(OPTIONS);
    studio.describeByHand();
    let isDiscovered = false;
    void models.discover(OPTIONS, true).then(() => {
      isDiscovered = true;
    });
    await settled();
    // A press meanwhile: the app refuses the connection, and the page loads the model itself.
    void models.request(OPTIONS);
    await settled();
    studio.connection().refuse("service_failed");
    await settled();
    expect(pagePorts.length).toBe(1);
    // The app's late word that its engine is loaded is nothing to a page that is no longer on it.
    const lateAnswer = { offered: true, protocol: 1, isLoaded: true, downloadBytes: 0 };
    studio.describes[studio.describes.length - 1].answer(lateAnswer);
    await settled();
    expect(isDiscovered).toBe(true);
    expect(studio.connects.length).toBe(1);
    expect(pagePorts.length).toBe(1);
  });

  it("connects when the model is asked for, and loads it over the app's connection", async () => {
    const { models, studio, pagePorts, offer, loadState } = studioHarness();
    void models.probe(OPTIONS);
    await offer();
    const requested = models.request(OPTIONS);
    await settled();
    expect(loadState()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    expect(studio.connects.length).toBe(1);
    studio.connection().accept();
    await settled();
    expect(studio.connection().posted).toEqual([{ type: "load", engineId: ENGINE_ID, assetBase: OPTIONS.assetBase }]);
    studio.connection().say({ type: "hello", loaded: null });
    studio.connection().say({ type: "loading" });
    studio.connection().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(pagePorts).toEqual([]);
  });

  it("follows a load in the order the app's service tells it: loading first, each chunk of a download, loading again, ready", async () => {
    const { queryClient, models, studio, offer, progress } = studioHarness();
    await offer({ downloadBytes: 66_910_619 });
    const { observer, seen } = observe(queryClient, models);
    const requested = models.request(OPTIONS);
    await settled();
    studio.connection().accept();
    await settled();
    const service = studio.connection();
    service.say({ type: "hello", loaded: null });
    // The page's own worker says ``loading`` once, after the files; the service says it as every load starts
    // too, which is no word of a download: a load from the app's own files says nothing more until it is ready.
    service.say({ type: "loading" });
    expect(progress()).toBeUndefined();
    // A download is told chunk by chunk, some two thousand of them for the model's 67 MB.
    const totalBytes = 66_910_619;
    const told: unknown[] = [];
    for (let chunk = 1; chunk <= 2000; chunk += 1) {
      service.say({ type: "progress", loadedBytes: Math.round((totalBytes * chunk) / 2000), totalBytes });
      if (chunk % 500 === 0) told.push(progress());
    }
    expect(told).toEqual([
      { loadedBytes: 16_727_655, totalBytes },
      { loadedBytes: 33_455_310, totalBytes },
      { loadedBytes: 50_182_964, totalBytes },
      { loadedBytes: totalBytes, totalBytes },
    ]);
    // The files are in hand and the engine is being built: the download stays told, whole, until the load ends.
    service.say({ type: "loading" });
    expect(progress()).toEqual({ loadedBytes: totalBytes, totalBytes });
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    service.say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(progress()).toBeNull();
    // A surface saw the load run once and end: at no word of the service's did it go back.
    expect(seen.filter((state, index) => state !== seen[index - 1])).toEqual([
      "pending/fetching",
      "success/fetching",
      "success/idle",
    ]);
  });

  it("waits for the app's answer when the model is asked for before it has come, with the load in flight from the ask", async () => {
    const { queryClient, models, studio, channel, pagePorts, offer } = studioHarness();
    const { observer } = observe(queryClient, models);
    const requested = models.request(OPTIONS);
    // A surface that shows the load a press asked for shows it from the press, and takes a second press for one
    // on that load, however long the app is about answering.
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    await settled();
    expect(studio.connects).toEqual([]);
    expect(pagePorts).toEqual([]);
    // The workspace's other pages are told once it is known which engine was asked.
    expect(channel.posted).toEqual([]);
    await offer();
    expect(channel.posted).toEqual([{ type: "speech-model-requested", engineId: ENGINE_ID, transport: "studio" }]);
    expect(studio.connects.length).toBe(1);
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("is the page's own, for good, when its port is needed before the app has answered", async () => {
    const { models, studio, pagePorts, offer } = studioHarness();
    void models.probe(OPTIONS);
    const client = models.engine(OPTIONS);
    expect(pagePorts.length).toBe(1);
    await offer({ isLoaded: true });
    expect(models.engine(OPTIONS)).toBe(client);
    const requested = models.request(OPTIONS);
    await settled();
    expect(studio.connects).toEqual([]);
    expect(pagePorts[0].loadsAsked()).toBe(1);
    pagePorts[0].say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("tells the workspace's other pages the model is asked for, and connects on hearing one of them ask", async () => {
    const asking = studioHarness();
    void asking.models.probe(OPTIONS);
    await asking.offer();
    void asking.models.request(OPTIONS);
    await settled();
    const asked = { type: "speech-model-requested", engineId: ENGINE_ID, transport: "studio" };
    expect(asking.channel.posted).toEqual([asked]);

    // Someone asked to dictate in this workspace, so the service is starting anyway: a page that hears it
    // connects, and learns the model came ready as it does from a worker the pages share.
    const hearing = studioHarness();
    await hearing.offer();
    await mount(hearing.models);
    expect(hearing.studio.connects).toEqual([]);
    hearing.channel.hear(asked);
    await settled();
    expect(hearing.studio.connects.length).toBe(1);
    hearing.studio.connection().accept();
    await settled();
    expect(hearing.studio.connection().posted).toEqual([]);
    hearing.studio.connection().say(READY);
    expect(hearing.loadState()).toMatchObject({ status: "success", data: LOADED });
  });

  it("starts nothing in the app when a page on its own worker asks for the model", async () => {
    // Two pages of one workspace: the app serves one, and has refused the other, which runs its own worker.
    const served = studioHarness();
    await served.offer();
    await mount(served.models);
    const own = studioHarness();
    void own.models.probe(OPTIONS);
    own.studio.describes[0].answer({ offered: false, reason: "engine_mismatch" });
    await settled();

    void own.models.request(OPTIONS);
    await settled();
    expect(own.pagePorts.length).toBe(1);
    expect(own.channel.posted).toEqual([{ type: "speech-model-requested", engineId: ENGINE_ID }]);
    for (const said of own.channel.posted) served.channel.hear(said);
    await settled();
    // Nobody asked to dictate on the app's engine, and its page has nothing to learn from another's worker.
    expect(served.studio.connects).toEqual([]);
    expect(served.pagePorts).toEqual([]);
  });
});

describe("falling back from the app's speech service to the page's own worker", () => {
  /** A page the app offered its service to, with a request for the model under way and observed. */
  async function requesting() {
    const page = studioHarness();
    void page.models.probe(OPTIONS);
    await page.offer();
    const { observer } = observe(page.queryClient, page.models);
    const requested = page.models.request(OPTIONS);
    await settled();
    return { ...page, observer, requested };
  }

  it("loads in the page's worker, within the same request, when the app refuses the connection", async () => {
    const { models, studio, pagePorts, pagePort, observer, requested, progress } = await requesting();
    studio.connection().refuse("service_failed");
    await settled();
    // The request is still the one the person is watching, now running in the page.
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    expect(pagePorts.length).toBe(1);
    expect(pagePort().sent).toEqual([{ type: "load", engineId: ENGINE_ID, assetBase: OPTIONS.assetBase }]);
    pagePort().say({ type: "progress", loadedBytes: 10, totalBytes: 100 });
    expect(progress()).toEqual({ loadedBytes: 10, totalBytes: 100 });
    pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(observer.getCurrentResult()).toMatchObject({ status: "success", fetchStatus: "idle", data: LOADED });
    // The page is its own for good: nothing more is asked of the app.
    expect(studio.connects.length).toBe(1);
    expect(models.engine(OPTIONS).isDead).toBe(false);
    expect(pagePorts.length).toBe(1);
  });

  it("does the same when the app's connection is lost while the service loads", async () => {
    const { studio, pagePort, observer, requested, progress } = await requesting();
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "progress", loadedBytes: 5, totalBytes: 50 });
    expect(progress()).toEqual({ loadedBytes: 5, totalBytes: 50 });
    studio.connection().close("service_exited");
    await settled();
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    // The service's progress is not the page's own download's.
    expect(progress()).toBeNull();
    expect(pagePort().loadsAsked()).toBe(1);
    pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("does the same when the service says it could not load, and lets the app's connection go", async () => {
    const { studio, pagePort, observer, requested } = await requesting();
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "load-error", message: "the speech runtime would not start", filePath: null });
    await settled();
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    expect(studio.connection().isClosedByPage).toBe(true);
    expect(pagePort().loadsAsked()).toBe(1);
    pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("does the same ten seconds on when the app makes the connection and its service then says nothing", async () => {
    const { studio, pagePorts, pagePort, observer, requested } = await requesting();
    studio.connection().accept();
    await vi.advanceTimersByTimeAsync(9_999);
    expect(pagePorts).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    // Well short of the time a load may go quiet for (``DEFAULT_LOAD_STALL_TIMEOUT_MS``).
    expect(observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    expect(studio.connection().isClosedByPage).toBe(true);
    expect(pagePort().loadsAsked()).toBe(1);
    pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("tells a load that fails in the page's worker too as that failure, and asks the page's worker alone from then on", async () => {
    const { models, studio, pagePorts, pagePort, requested, loadState, probeDownload } = await requesting();
    studio.connection().refuse("service_failed");
    await settled();
    const failure = requested.catch((error: unknown) => error);
    pagePort().say({ type: "load-error", message: "config.json could not be downloaded", filePath: "config.json" });
    const error = await failure;
    expect(error).toBeInstanceOf(EngineLoadError);
    expect((error as EngineLoadError).filePath).toBe("config.json");
    expect(loadState()).toMatchObject({ status: "error", fetchStatus: "idle" });
    const retried = models.request(OPTIONS);
    await settled();
    expect(studio.connects.length).toBe(1);
    expect(pagePorts.length).toBe(1);
    expect(pagePort().loadsAsked()).toBe(2);
    pagePort().say(READY);
    await expect(retried).resolves.toEqual(LOADED);
    // What a load costs is now what the page's own store lacks: asked once as the page fell back, and now.
    expect(await models.probe(OPTIONS)).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    expect(probeDownload).toHaveBeenCalledTimes(2);
  });

  it("tells whoever drew from the probe that a load now costs what the page's own worker says", async () => {
    const { models, queryClient, studio, pagePort, requested, probeDownload } = await requesting();
    const kept = () => queryClient.getQueryData(models.fallBackProbeQueryKey(OPTIONS));
    // Nothing is kept for an engine that runs where it was chosen to, and the page's store is not asked.
    expect(models.fallBackProbeQueryKey(OPTIONS)).toEqual(["speech-model-fall-back-probe", ENGINE_ID]);
    expect(kept()).toBeUndefined();
    expect(probeDownload).not.toHaveBeenCalled();
    let answerProbe: (probe: { isDownloaded: boolean; totalBytes: number }) => void = () => undefined;
    probeDownload.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answerProbe = resolve;
        }),
    );
    studio.connection().refuse("service_failed");
    await settled();
    // Fallen back, with the page's store still to answer: what the app said holds no longer.
    expect(kept()).toBeNull();
    expect(probeDownload).toHaveBeenCalledWith(OPTIONS);
    answerProbe({ isDownloaded: false, totalBytes: 66_910_619 });
    await settled();
    expect(kept()).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    pagePort().say(READY);
    await requested;
    expect(probeDownload).toHaveBeenCalledTimes(1);
  });

  it("leaves what a load costs unknown, and says so once, when the page's own store cannot be asked", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    try {
      const { models, queryClient, studio, pagePort, requested, probeDownload } = await requesting();
      probeDownload.mockRejectedValueOnce(new Error("no storage"));
      studio.connection().refuse("service_failed");
      await settled();
      expect(queryClient.getQueryData(models.fallBackProbeQueryKey(OPTIONS))).toBeNull();
      expect(warn).toHaveBeenCalledTimes(1);
      expect(warn).toHaveBeenCalledWith(expect.stringContaining("no storage"));
      // The load itself is none the worse.
      pagePort().say(READY);
      await expect(requested).resolves.toEqual(LOADED);
    } finally {
      warn.mockRestore();
    }
  });

  it("takes the page's store for holding the files once the page's worker has loaded the model, whatever it said before", async () => {
    const { models, queryClient, studio, pagePort, requested, probeDownload } = await requesting();
    let answerProbe: (probe: { isDownloaded: boolean; totalBytes: number }) => void = () => undefined;
    probeDownload.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answerProbe = resolve;
        }),
    );
    studio.connection().refuse("service_failed");
    await settled();
    pagePort().say(READY);
    await requested;
    // The store was asked before the download that has since finished.
    answerProbe({ isDownloaded: false, totalBytes: 66_910_619 });
    await settled();
    expect(queryClient.getQueryData(models.fallBackProbeQueryKey(OPTIONS))).toEqual({
      isDownloaded: true,
      totalBytes: 66_910_619,
      isAtHand: false,
    });
  });
});

describe("an engine the app's speech service lets go of under a dictation", () => {
  /** A page whose model the app's service has loaded, as when a dictation is running on it. */
  async function loaded() {
    const page = studioHarness();
    void page.models.probe(OPTIONS);
    await page.offer();
    const requested = page.models.request(OPTIONS);
    await settled();
    page.studio.connection().accept();
    await settled();
    page.studio.connection().say(READY);
    await requested;
    /** What the page has sent on the app's newest connection, by type. */
    const sentTypes = (): unknown[] =>
      page.studio.connection().posted.map((message) => (message as { type: unknown }).type);
    return { ...page, sentTypes };
  }

  it("runs a job sent after the connection was lost on a new one, once the service has loaded the model again", async () => {
    const { models, studio, pagePorts, sentTypes, loadState } = await loaded();
    const inFlight = models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch((error: unknown) => error);
    expect(sentTypes()).toEqual(["load", "transcribe"]);
    studio.connection().close("service_exited");
    expect(await inFlight).toBeInstanceOf(EngineWorkerLostError);
    expect(loadState()).toMatchObject({ status: "pending", fetchStatus: "idle" });

    // The dictation tries the job again, as it does after any lost worker.
    const retried = models.engine(OPTIONS).transcribe(new Float32Array(4));
    await settled();
    expect(studio.connects.length).toBe(2);
    studio.connection().accept();
    await settled();
    // A service started afresh holds nothing: the job waits for the model rather than failing on its absence.
    expect(sentTypes()).toEqual(["load"]);
    studio.connection().say({ type: "hello", loaded: null });
    studio.connection().say(READY);
    await settled();
    expect(sentTypes()).toEqual(["load", "transcribe"]);
    const job = studio.connection().posted[1] as { id: number };
    studio.connection().say({ type: "result", id: job.id, text: "hello again", words: null });
    await expect(retried).resolves.toEqual({ text: "hello again", words: null });
    expect(pagePorts).toEqual([]);
  });

  it("loads the model again, on the connection it has, for a job sent after the service released its engine", async () => {
    const { models, studio, sentTypes, loadState } = await loaded();
    // The service lets an engine nobody has used for a while go, and says so.
    studio.connection().say({ type: "unloaded" });
    expect(loadState()).toMatchObject({ status: "pending", fetchStatus: "idle" });
    const job = models.engine(OPTIONS).transcribe(new Float32Array(4));
    await settled();
    expect(studio.connects.length).toBe(1);
    expect(sentTypes()).toEqual(["load", "load"]);
    studio.connection().say(READY);
    await settled();
    expect(sentTypes()).toEqual(["load", "load", "transcribe"]);
    const sent = studio.connection().posted[2] as { id: number };
    studio.connection().say({ type: "result", id: sent.id, text: "still here", words: null });
    await expect(job).resolves.toEqual({ text: "still here", words: null });
  });

  it("runs the job in the page's own worker when the app will not have the page back", async () => {
    const { models, studio, pagePorts, pagePort } = await loaded();
    studio.connection().close("service_exited");
    const retried = models.engine(OPTIONS).transcribe(new Float32Array(4));
    await settled();
    studio.connection().refuse("service_failed");
    await settled();
    // The page's worker loads the model, a download where the page never kept it, and then runs the job.
    expect(pagePorts.length).toBe(1);
    expect(pagePort().sent.map((message) => message.type)).toEqual(["load"]);
    pagePort().say(READY);
    await settled();
    expect(pagePort().sent.map((message) => message.type)).toEqual(["load", "transcribe"]);
    const sent = pagePort().sent[1] as { id: number };
    pagePort().say({ type: "result", id: sent.id, text: "from the page", words: null });
    await expect(retried).resolves.toEqual({ text: "from the page", words: null });
    expect(studio.connects.length).toBe(2);
  });

  it("tells a job whose model can be loaded nowhere why, and asks again at the next", async () => {
    const { models, studio, pagePort } = await loaded();
    studio.connection().close("service_exited");
    const failed = models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch((error: unknown) => error);
    await settled();
    studio.connection().refuse("service_failed");
    await settled();
    pagePort().say({ type: "load-error", message: "config.json could not be downloaded", filePath: "config.json" });
    expect(await failed).toBeInstanceOf(EngineLoadError);
    const again = models.engine(OPTIONS).transcribe(new Float32Array(4));
    await settled();
    expect(pagePort().loadsAsked()).toBe(2);
    pagePort().say(READY);
    await settled();
    const sent = pagePort().sent[2] as { id: number };
    pagePort().say({ type: "result", id: sent.id, text: "at last", words: null });
    await expect(again).resolves.toEqual({ text: "at last", words: null });
  });

  /** Lose the app's newest connection under a job, which fails as lost. */
  async function loseUnderAJob(page: Awaited<ReturnType<typeof loaded>>): Promise<void> {
    const job = page.models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch((error: unknown) => error);
    await settled();
    if (page.loadState()?.status !== "success") {
      page.studio.connection().accept();
      await settled();
      page.studio.connection().say(READY);
      await settled();
    }
    page.studio.connection().close("service_exited");
    expect(await job).toBeInstanceOf(EngineWorkerLostError);
  }

  it("gives up a service that is lost twice running with no job answered, rather than going round again", async () => {
    const page = await loaded();
    await loseUnderAJob(page);
    expect(page.queryClient.getQueryData(page.models.fallBackProbeQueryKey(OPTIONS))).toBeUndefined();
    await loseUnderAJob(page);
    expect(page.studio.connects.length).toBe(2);
    // A surface that drew the model as at hand hears that it is the page's own to load from here.
    await settled();
    expect(page.queryClient.getQueryData(page.models.fallBackProbeQueryKey(OPTIONS))).toEqual({
      isDownloaded: false,
      totalBytes: 66_910_619,
      isAtHand: false,
    });
    // The third try is the page's own worker's, and it is the last place the page looks.
    const job = page.models.engine(OPTIONS).transcribe(new Float32Array(4));
    await settled();
    expect(page.studio.connects.length).toBe(2);
    expect(page.pagePorts.length).toBe(1);
    page.pagePort().say(READY);
    await settled();
    const sent = page.pagePort().sent[1] as { id: number };
    page.pagePort().say({ type: "result", id: sent.id, text: "in the page", words: null });
    await expect(job).resolves.toEqual({ text: "in the page", words: null });
  });

  it("forgets a lost job once the service has loaded the model again with no job waiting on it", async () => {
    const page = await loaded();
    // A dictation's last job is lost, and nothing tries it again.
    await loseUnderAJob(page);
    // Hours on, a press asks for the model, and the service loads it on a new connection.
    const requested = page.models.request(OPTIONS);
    await settled();
    page.studio.connection().accept();
    await settled();
    page.studio.connection().say(READY);
    await requested;
    // A job lost in the dictation that follows is that dictation's first, and the app is asked again.
    await loseUnderAJob(page);
    void page.models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch(() => undefined);
    await settled();
    expect(page.studio.connects.length).toBe(3);
    expect(page.pagePorts).toEqual([]);
  });

  it("lets a dictation's lane recover by itself: the commit in flight is tried again and lands, with its audio whole", async () => {
    const { models, studio, pagePorts, sentTypes } = await loaded();
    // The lane a dictation runs its jobs on, asking for the page's port at every job as a dictation does.
    const onHeld = vi.fn();
    const lane = new TranscriptionScheduler((audio) => models.engine(OPTIONS).transcribe(audio), { onHeld });
    const spoken = new Float32Array([0.25, -0.5, 0.75]);
    const committed = lane.commit(spoken);
    const queuedBehind = lane.commit(new Float32Array([0.1]));
    await settled();
    studio.connection().close("service_exited");
    await settled();
    // The lane's own retry found the service again and is waiting on the model, not on the person.
    expect(studio.connects.length).toBe(2);
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await settled();
    expect(sentTypes()).toEqual(["load", "transcribe"]);
    const retried = studio.connection().posted[1] as { id: number; audio: ArrayBuffer };
    // Every hop copied the first attempt's audio, so the second sends the same samples.
    expect(Array.from(new Float32Array(retried.audio))).toEqual([0.25, -0.5, 0.75]);
    studio.connection().say({ type: "result", id: retried.id, text: "the first words", words: null });
    await expect(committed).resolves.toEqual({ text: "the first words", words: null });
    await settled();
    const next = studio.connection().posted[2] as { id: number };
    studio.connection().say({ type: "result", id: next.id, text: "and the next", words: null });
    await expect(queuedBehind).resolves.toEqual({ text: "and the next", words: null });
    expect(onHeld).not.toHaveBeenCalled();
    expect(studio.connects.length).toBe(2);
    expect(pagePorts).toEqual([]);
  });

  it("keeps a service however often it goes away while nothing is asked of it", async () => {
    const page = await loaded();
    for (let restarts = 1; restarts <= 3; restarts += 1) {
      // The service goes away with no job running, and the next press of the mic asks for the model again.
      page.studio.connection().close("service_exited");
      const requested = page.models.request(OPTIONS);
      await settled();
      expect(page.studio.connects.length).toBe(1 + restarts);
      page.studio.connection().accept();
      await settled();
      page.studio.connection().say(READY);
      await expect(requested).resolves.toEqual(LOADED);
    }
    expect(page.pagePorts).toEqual([]);
  });

  it("keeps a service that answers a job between two losses: each loss is then its first", async () => {
    const page = await loaded();
    await loseUnderAJob(page);
    // The service comes back and does its work.
    const answered = page.models.engine(OPTIONS).transcribe(new Float32Array(4));
    await settled();
    page.studio.connection().accept();
    await settled();
    page.studio.connection().say(READY);
    await settled();
    const sent = page.studio.connection().posted[1] as { id: number };
    page.studio.connection().say({ type: "result", id: sent.id, text: "back", words: null });
    await expect(answered).resolves.toEqual({ text: "back", words: null });
    await loseUnderAJob(page);
    // Lost again, but not twice running: the page asks the app once more.
    void page.models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch(() => undefined);
    await settled();
    expect(page.studio.connects.length).toBe(3);
    expect(page.pagePorts).toEqual([]);
  });
});

describe("a page that is going away", () => {
  it("closes its connection to the app's engine, and should it come back asks the app anew", async () => {
    const { models, studio, pagePorts, offer, loadState, pageGoes } = studioHarness();
    await offer();
    const requested = models.request(OPTIONS);
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await requested;
    // The app holds the connection, which outlives the page unless the page or a relay above it closes it.
    pageGoes();
    expect(studio.connection().isClosedByPage).toBe(true);
    await settled();
    // The page no longer knows what the engine holds, and going started nothing.
    expect(loadState()?.data).toBeUndefined();
    expect(studio.connects.length).toBe(1);
    expect(pagePorts).toEqual([]);
    // A page the browser brings back is the app's to serve still.
    const again = models.request(OPTIONS);
    await settled();
    expect(studio.connects.length).toBe(2);
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await expect(again).resolves.toEqual(LOADED);
    expect(pagePorts).toEqual([]);
  });

  it("does not take its own letting go for the app's service failing a load, and loads nothing in the page", async () => {
    const { models, studio, pagePorts, offer, pageGoes } = studioHarness();
    await offer();
    const requested = models.request(OPTIONS).catch((error: unknown) => error);
    await settled();
    studio.connection().accept();
    await settled();
    pageGoes();
    expect(await requested).toBeInstanceOf(EngineWorkerLostError);
    await settled();
    // A download begun by a page that is leaving would be for nobody.
    expect(pagePorts).toEqual([]);
    // And the page, should it come back, is the app's to serve still.
    void models.request(OPTIONS);
    await settled();
    expect(studio.connects.length).toBe(2);
    expect(pagePorts).toEqual([]);
  });

  it("does not count a job it let go of against the app's service", async () => {
    const { models, studio, pagePorts, offer, pageGoes } = studioHarness();
    await offer();
    const requested = models.request(OPTIONS);
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await requested;
    const letGo = models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch((error: unknown) => error);
    await settled();
    pageGoes();
    expect(await letGo).toBeInstanceOf(EngineWorkerLostError);
    // The page comes back and is dictated on again, and the service is lost under a job: the first it has lost.
    const asked = models.request(OPTIONS);
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await asked;
    const lost = models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch((error: unknown) => error);
    await settled();
    studio.connection().close("service_exited");
    expect(await lost).toBeInstanceOf(EngineWorkerLostError);
    void models
      .engine(OPTIONS)
      .transcribe(new Float32Array(4))
      .catch(() => undefined);
    await settled();
    expect(studio.connects.length).toBe(3);
    expect(pagePorts).toEqual([]);
  });

  it("opens nothing more as it goes, whatever is tried again on its way out", async () => {
    const { models, studio, pagePorts, channel, offer, pageGoes } = studioHarness();
    await offer();
    await mount(models);
    const requested = models.request(OPTIONS);
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say(READY);
    await requested;
    // A dictation is running as the page goes, and its lane tries what failed again, as it does after any loss.
    const lane = new TranscriptionScheduler((audio) => models.engine(OPTIONS).transcribe(audio), { onHeld: vi.fn() });
    const words = lane.commit(new Float32Array(4)).catch((error: unknown) => error);
    await settled();
    pageGoes();
    await settled();
    // Nor does word of another page's asking bring a page that has gone back to the app.
    channel.hear({ type: "speech-model-requested", engineId: ENGINE_ID, transport: "studio" });
    await settled();
    expect(studio.connects.length).toBe(1);
    expect(pagePorts).toEqual([]);
    lane.clear();
    expect(await words).toBeInstanceOf(Error);
  });

  it("leaves the page's own worker alone, which goes with the page", async () => {
    const { models, ports, port, loadState, pageGoes } = harness();
    const client = models.engine(OPTIONS);
    port().say(READY);
    pageGoes();
    expect(client.isDead).toBe(false);
    expect(models.engine(OPTIONS)).toBe(client);
    expect(loadState()).toMatchObject({ status: "success", data: LOADED });
    expect(ports.length).toBe(1);
  });
});

/** A workspace: the one worker (the real host, its download in the test's hands), and pages that reach it over
 *  ports and each other over a channel, both delivering as the real ones do: later, and in order. */
function workspace() {
  let reportProgress: (loadedBytes: number, totalBytes: number) => void = () => undefined;
  let finishDownload: () => void = () => undefined;
  const loadsStarted = vi.fn();
  const host = createWorkerHost({
    loadEngine: async () => ({ transcribe: async () => ({ text: "", words: null }), dispose: async () => undefined }),
    download: async (_spec, files, options = {}) => {
      loadsStarted();
      reportProgress = options.onProgress ?? reportProgress;
      await new Promise<void>((resolve) => {
        finishDownload = resolve;
      });
      return new Map(files.map((file) => [file.path, new ArrayBuffer(1)]));
    },
    store: NO_FILE_STORE,
  });
  const later = (deliver: () => void): void => void Promise.resolve().then(deliver);
  const openPort = (): EngineWorkerPort => {
    const pagePort: EngineWorkerPort = {
      onmessage: null,
      postMessage: (message) => later(() => void handle(message)),
    };
    const handle = host.connect({
      postMessage: (message) => later(() => pagePort.onmessage?.({ data: message } as MessageEvent<WorkerMessage>)),
    });
    return pagePort;
  };
  const channels: FakeChannel[] = [];
  const openPage = () => {
    const queryClient = createVoiceQueryClient();
    const channel = new FakeChannel();
    channel.postMessage = (message) => {
      for (const other of channels) if (other !== channel) later(() => other.hear(message));
    };
    channels.push(channel);
    const pageWorker = pageWorkerTransport({
      isShared: true,
      probeDownload: async () => ({ isDownloaded: true, totalBytes: 66_910_619 }),
      openPort,
    });
    const models = createSpeechModels({
      queryClient,
      chooseTransport: () => pageWorker,
      pageWorker,
      studio: null,
      connect: connectEngineWorker,
      createChannel: () => channel,
      whenPageGoes: () => undefined,
    });
    return {
      models,
      ...observe(queryClient, models),
      progress: () => queryClient.getQueryData(models.progressQueryKey(OPTIONS)),
    };
  };
  return {
    openPage,
    loadsStarted,
    reportProgress: (loadedBytes: number, totalBytes: number) => reportProgress(loadedBytes, totalBytes),
    finishDownload: () => finishDownload(),
  };
}

describe("the pages of a workspace", () => {
  it("stay in step through the one worker: a load one page asks for is every page's, then and for a page opened after", async () => {
    const { openPage, loadsStarted, reportProgress, finishDownload } = workspace();
    const asking = openPage();
    const watching = openPage();
    await asking.models.discover(OPTIONS, false);
    await watching.models.discover(OPTIONS, false);

    const requested = asking.models.request(OPTIONS);
    await settled();
    reportProgress(40, 100);
    await settled();
    expect(asking.observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    expect(asking.progress()).toEqual({ loadedBytes: 40, totalBytes: 100 });
    // The page that did not ask is not loading, and sees the load that is running.
    expect(watching.observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "idle" });
    expect(watching.progress()).toEqual({ loadedBytes: 40, totalBytes: 100 });

    // Asking too joins the load the worker is running.
    const joined = watching.models.request(OPTIONS);
    await settled();
    expect(watching.observer.getCurrentResult()).toMatchObject({ status: "pending", fetchStatus: "fetching" });
    finishDownload();
    await expect(requested).resolves.toEqual(LOADED);
    await expect(joined).resolves.toEqual(LOADED);
    await settled();
    for (const page of [asking, watching]) {
      expect(page.observer.getCurrentResult()).toMatchObject({
        status: "success",
        fetchStatus: "idle",
        data: LOADED,
      });
      expect(page.progress()).toBeNull();
    }

    // A page opened once the model is on the device finds it loaded without asking, and asking loads nothing.
    const opened = openPage();
    await opened.models.discover(OPTIONS, true);
    expect(opened.observer.getCurrentResult()).toMatchObject({ status: "success", data: LOADED });
    await expect(opened.models.request(OPTIONS)).resolves.toEqual(LOADED);
    expect(loadsStarted).toHaveBeenCalledTimes(1);
  });
});

describe("a page that learns late that the app offers its speech service", () => {
  const AT_HAND = { isDownloaded: true, totalBytes: 0, isAtHand: true };
  const changedProbe = (page: ReturnType<typeof studioHarness>) =>
    page.queryClient.getQueryData(page.models.fallBackProbeQueryKey(OPTIONS));

  it("runs its own worker while the app has not said, asking the app nothing", async () => {
    const page = studioHarness({ isOffered: false });
    expect(await page.models.probe(OPTIONS)).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    await page.models.discover(OPTIONS, false);
    expect(page.studio.describes).toEqual([]);
    expect(page.studio.connects).toEqual([]);
  });

  it("asks the app once it says yes, and has the mic redrawn from the app's answer, with nothing pressed", async () => {
    const page = studioHarness({ isOffered: false });
    await page.models.probe(OPTIONS);
    await page.models.discover(OPTIONS, false);
    expect(changedProbe(page)).toBeUndefined();

    page.studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    page.studio.becomeOffered();
    await settled();
    expect(page.studio.describes.length).toBeGreaterThan(0);
    expect(changedProbe(page)).toEqual(AT_HAND);
    // Nothing loaded is held, so nothing is connected to.
    expect(page.studio.connects).toEqual([]);

    const requested = page.models.request(OPTIONS);
    await settled();
    expect(page.studio.connects.length).toBe(1);
    page.studio.connection().accept();
    await settled();
    page.studio.connection().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(page.pagePorts).toEqual([]);
  });

  it("connects to the app's engine on a late yes when the app says it is loaded, as a composer mounting would", async () => {
    const page = studioHarness({ isOffered: false });
    await page.models.probe(OPTIONS);
    await page.models.discover(OPTIONS, false);
    page.studio.describeAs({ offered: true, protocol: 1, isLoaded: true, downloadBytes: 0 });
    page.studio.becomeOffered();
    await settled();
    expect(page.studio.connects.length).toBe(1);
    page.studio.connection().accept();
    page.studio.connection().say({ type: "hello", loaded: { engineId: ENGINE_ID } });
    await settled();
    expect(page.loadState()?.data).toEqual(LOADED);
  });

  it("lets go of its own worker on a late yes where that worker held nothing", async () => {
    const page = studioHarness({ isOffered: false });
    page.probeDownload.mockResolvedValue({ isDownloaded: true, totalBytes: 66_910_619 });
    const discovered = page.models.discover(OPTIONS, true);
    await settled();
    expect(page.pagePorts.length).toBe(1);
    page.pagePort().say({ type: "hello", loaded: null });
    await discovered;

    page.studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    page.studio.becomeOffered();
    await settled();
    expect(page.pagePort().isClosed).toBe(true);
    const requested = page.models.request(OPTIONS);
    await settled();
    expect(page.studio.connects.length).toBe(1);
    page.studio.connection().accept();
    await settled();
    page.studio.connection().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("stays on its own worker once a load has begun there, whatever the app says after", async () => {
    const page = studioHarness({ isOffered: false });
    const requested = page.models.request(OPTIONS);
    await settled();
    expect(page.pagePorts.length).toBe(1);
    page.studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    page.studio.becomeOffered();
    await settled();
    expect(page.studio.describes).toEqual([]);
    page.pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(page.studio.connects).toEqual([]);
    expect(changedProbe(page)).toBeUndefined();
  });

  it("stays on its own worker once it finds that worker's engine loaded, whatever the app says after", async () => {
    const page = studioHarness({ isOffered: false });
    const discovered = page.models.discover(OPTIONS, true);
    await settled();
    page.pagePort().say({ type: "hello", loaded: { engineId: ENGINE_ID } });
    await discovered;
    expect(page.loadState()?.data).toEqual(LOADED);
    page.studio.becomeOffered();
    await settled();
    expect(page.studio.describes).toEqual([]);
    expect(page.pagePort().isClosed).toBe(false);
  });

  it("is on its own worker for good once the app, asked on its late yes, refuses", async () => {
    const page = studioHarness({ isOffered: false });
    await page.models.probe(OPTIONS);
    page.studio.describeAs({ offered: false, reason: "shared_workspace" });
    page.studio.becomeOffered();
    await settled();
    expect(page.studio.describes.length).toBe(1);
    expect(changedProbe(page)).toBeUndefined();
    const requested = page.models.request(OPTIONS);
    await settled();
    expect(page.studio.connects).toEqual([]);
    page.pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  /** A page whose own store has not yet answered the composer's first question: the test answers it when it says. */
  const pageStillAskingItsStore = () => {
    const page = studioHarness({ isOffered: false });
    let answer: (probe: { isDownloaded: boolean; totalBytes: number }) => void = () => undefined;
    page.probeDownload.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const mounting = page.models.probe(OPTIONS);
    const storeAnswers = (): void => answer({ isDownloaded: false, totalBytes: 66_910_619 });
    return { page, mounting, storeAnswers };
  };

  it("is the app's to serve when the page's own store answers a composer's first question while the app, on its late yes, is being asked", async () => {
    const { page, mounting, storeAnswers } = pageStillAskingItsStore();
    await settled();
    page.studio.becomeOffered();
    await settled();
    expect(page.studio.describes.length).toBe(1);

    storeAnswers();
    await settled();
    await page.offer();

    // The composer draws its mic from the app's answer, and a press connects to the app.
    expect(await mounting).toEqual(AT_HAND);
    const requested = page.models.request(OPTIONS);
    await settled();
    expect(page.studio.connects.length).toBe(1);
    page.studio.connection().accept();
    await settled();
    page.studio.connection().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
    expect(page.pagePorts).toEqual([]);
  });

  it("tells a composer what the app says when the page's own store answers its first question after the app has taken the engine", async () => {
    const { page, mounting, storeAnswers } = pageStillAskingItsStore();
    await settled();
    page.studio.becomeOffered();
    await page.offer();
    expect(changedProbe(page)).toEqual(AT_HAND);

    storeAnswers();
    expect(await mounting).toEqual(AT_HAND);
  });

  it("tells a composer its own store's answer once an app that said yes and then answers nothing has been waited out", async () => {
    const { page, mounting, storeAnswers } = pageStillAskingItsStore();
    let answered: unknown = "nothing yet";
    void mounting.then((probe) => (answered = probe));
    await settled();
    page.studio.becomeOffered();
    await settled();
    storeAnswers();
    await settled();
    expect(answered).toBe("nothing yet");

    await vi.advanceTimersByTimeAsync(STUDIO_DESCRIBE_TIMEOUT_MS);
    expect(answered).toEqual({ isDownloaded: false, totalBytes: 66_910_619, isAtHand: false });
    const requested = page.models.request(OPTIONS);
    await settled();
    expect(page.studio.connects).toEqual([]);
    page.pagePort().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });
});

describe("a page and an app's speech service, end to end", () => {
  it("dictates through the app's engine over a boundary that copies everything: asked, connected, loaded, transcribed", async () => {
    // The service: the worker's own host, which the app's is specified to behave as, reached only through
    // copies, as a page reaches an app.
    const heardByEngine: number[][] = [];
    const host = createWorkerHost({
      loadEngine: async () => ({
        transcribe: async (samples) => {
          heardByEngine.push(Array.from(samples));
          return { text: "spoken words", words: null };
        },
        dispose: async () => undefined,
      }),
      download: async (_spec, files) => new Map(files.map((file) => [file.path, new ArrayBuffer(1)])),
      store: NO_FILE_STORE,
    });
    const later = (deliver: () => void): void => void Promise.resolve().then(deliver);
    const asked: StudioVoiceRequest[] = [];
    let connections = 0;
    // The app as the page reaches it: every message copied on its way, and each answer delivered a turn later
    // to the handler of its type, as the embed contract's endpoint delivers it.
    const handlerByType = new Map<string, (message: Record<string, unknown>) => void>();
    const answer = (type: string, fields: Record<string, unknown>): void =>
      later(() => handlerByType.get(type)?.(structuredClone({ type, ...fields })));
    const engineByConnection = new Map<string, (message: PageMessage) => void>();
    const channel: StudioVoiceChannel = {
      types: VOICE_TYPES,
      setHandler: (type, handler) => void handlerByType.set(type, handler),
      send: (type, sent) => {
        const payload = structuredClone(sent);
        if (type === VOICE_TYPES.describe) {
          asked.push(payload.request as StudioVoiceRequest);
          answer(VOICE_TYPES.offer, {
            callId: payload.callId,
            offer: { offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 },
          });
        } else if (type === VOICE_TYPES.connect) {
          connections += 1;
          const connectionId = String(payload.connectionId);
          engineByConnection.set(
            connectionId,
            host.connect({ postMessage: (message) => answer(VOICE_TYPES.message, { connectionId, message }) }),
          );
          answer(VOICE_TYPES.connected, { connectionId, ok: true });
        } else if (type === VOICE_TYPES.send) {
          const handle = engineByConnection.get(String(payload.connectionId));
          later(() => void handle?.(payload.message as PageMessage));
        }
      },
    };
    const queryClient = createVoiceQueryClient();
    const pageWorker = pageWorkerTransport({
      isShared: true,
      probeDownload: async () => ({ isDownloaded: false, totalBytes: 66_910_619 }),
      openPort: () => {
        throw new Error("the page's own worker has no part in this");
      },
    });
    const access = { channel, isOffered: () => true, onOffered: () => undefined };
    const models = createSpeechModels({
      queryClient,
      chooseTransport: (engineId) =>
        chooseEngineTransport(engineId, {
          studio: access,
          pageWorker,
          engineIdentity: (id) => ({ id, repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" }),
        }),
      pageWorker,
      studio: access,
      connect: connectEngineWorker,
      createChannel: () => null,
      whenPageGoes: () => undefined,
    });

    // The composer mounts: the mic is ready, and nothing is started.
    const probe = await models.probe(OPTIONS);
    expect(probe).toEqual({ isDownloaded: true, totalBytes: 0, isAtHand: true });
    await models.discover(OPTIONS, probe?.isDownloaded ?? false);
    // The app was asked as the page chose where its engine runs, and again for each thing the composer asked.
    const request = {
      protocol: 1,
      engine: { id: ENGINE_ID, repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" },
    };
    expect(asked).toEqual([request, request, request]);
    expect(connections).toBe(0);

    // The press: connect, load, and then the words.
    await expect(models.request(OPTIONS)).resolves.toEqual(LOADED);
    expect(connections).toBe(1);
    const samples = new Float32Array([0.5, -0.5, 0.25]);
    await expect(models.engine(OPTIONS).transcribe(samples)).resolves.toEqual({ text: "spoken words", words: null });
    expect(heardByEngine).toEqual([[0.5, -0.5, 0.25]]);
    // Copied, not moved: the page still holds what it sent.
    expect(Array.from(samples)).toEqual([0.5, -0.5, 0.25]);
  });
});

describe("the voice query client", () => {
  it("loads a model with the network reported down", async () => {
    onlineManager.setOnline(false);
    const { models, ports, port, loadState } = harness();
    const requested = models.request(OPTIONS);
    expect(ports.length).toBe(1);
    expect(loadState()?.fetchStatus).toBe("fetching");
    port().say(READY);
    await expect(requested).resolves.toEqual(LOADED);
  });

  it("tells a failed load once rather than asking the worker again by itself", async () => {
    const { queryClient, models, port } = harness();
    const { observer } = observe(queryClient, models);
    const refetched = observer.refetch();
    port().say({ type: "load-error", message: "no", filePath: null });
    await vi.advanceTimersByTimeAsync(60_000);
    expect((await refetched).status).toBe("error");
    expect(port().loadsAsked()).toBe(1);
  });

  it("keeps a loaded model loaded however long nothing looks at it", async () => {
    const { models, port } = harness();
    const requested = models.request(OPTIONS);
    port().say(READY);
    await requested;
    await vi.advanceTimersByTimeAsync(24 * 60 * 60 * 1000);
    const aDayOn = models.request(OPTIONS);
    expect(port().loadsAsked()).toBe(1);
    await expect(aDayOn).resolves.toEqual(LOADED);
  });
});

describe("the page's own speech models", () => {
  it("are one for the page, over the page's one query client", () => {
    expect(getVoiceQueryClient()).toBe(getVoiceQueryClient());
    expect(getSpeechModels()).toBe(getSpeechModels());
    expect(defaultSpeechModelsDeps().queryClient).toBe(getVoiceQueryClient());
  });

  it("hear the workspace on a channel of their own, where the realm has one, under the name every build shares", () => {
    const opened: string[] = [];
    vi.stubGlobal(
      "BroadcastChannel",
      class {
        constructor(name: string) {
          opened.push(name);
        }
      },
    );
    expect(defaultSpeechModelsDeps().createChannel()).not.toBeNull();
    // Pages of two builds of the chat are open at once during an update: each build has a worker of its own, but
    // they hear each other on this channel, so its name and its message keep their shape.
    expect(opened).toEqual(["workspace-voice:speech-model"]);
    vi.stubGlobal("BroadcastChannel", undefined);
    expect(defaultSpeechModelsDeps().createChannel()).toBeNull();
  });

  it("run every engine in the page's own worker, chosen at once, on a page whose app handed in no speech service", () => {
    const deps = defaultSpeechModelsDeps();
    expect(deps.pageWorker.kind).toBe("page-worker");
    expect(deps.chooseTransport(ENGINE_ID)).toBe(deps.pageWorker);
  });

  it("ask the speech service the page's app handed in, naming the engine as the registry pins it", async () => {
    const studio = fakeStudioService();
    offerStudioVoice(studio.access);
    const deps = defaultSpeechModelsDeps();
    const chosen = deps.chooseTransport(ENGINE_ID);
    expect(studio.describes.map((asked) => asked.request)).toEqual([
      {
        protocol: 1,
        engine: {
          id: ENGINE_ID,
          repo: "onnx-community/moonshine-base-ONNX",
          commit: "b1e9b6aae3c3c7298f10c3798393fdf38e8fbbad",
        },
      },
    ]);
    studio.describes[0].answer({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    expect((await chosen).kind).toBe("studio");
    // A refusal leaves the page as a browser has it.
    const refused = deps.chooseTransport(ENGINE_ID);
    studio.describes[1].answer({ offered: false, reason: "shared_workspace" });
    expect(await refused).toBe(deps.pageWorker);
  });

  it("ask nothing, and run in the page's own worker at once, where the page's app says the service is not offered", () => {
    const studio = fakeStudioService(false);
    offerStudioVoice(studio.access);
    const deps = defaultSpeechModelsDeps();
    expect(deps.chooseTransport(ENGINE_ID)).toBe(deps.pageWorker);
    expect(studio.describes).toEqual([]);
  });

  it("are told the page is going by the page's own pagehide, where the realm is a page's", () => {
    // What a frame's window is told as its iframe is taken out of the document, and any page as it is left.
    const listened: [string, () => void][] = [];
    vi.stubGlobal("addEventListener", (type: string, listener: () => void) => void listened.push([type, listener]));
    const letGo = vi.fn();
    defaultSpeechModelsDeps().whenPageGoes(letGo);
    expect(listened.map(([type]) => type)).toEqual(["pagehide"]);
    listened[0][1]();
    expect(letGo).toHaveBeenCalledTimes(1);
    // A realm with no events to listen for has no page to go.
    vi.stubGlobal("addEventListener", undefined);
    expect(() => defaultSpeechModelsDeps().whenPageGoes(letGo)).not.toThrow();
  });
});
