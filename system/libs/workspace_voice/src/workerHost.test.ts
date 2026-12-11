import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ModelDownloadError, downloadPinnedFiles } from "./download";
import type { DownloadOptions } from "./download";
import type { EngineSpec, PinnedFile } from "./engines";
import { engineSpec, pinnedFileUrl } from "./engines";
import type { SpeechEngine, TranscriptionResult } from "./speechEngine";
import type { PinnedFileStore } from "./fileStore";
import { cacheStorageFileStore } from "./fileStore";
import { fakeCacheStorage } from "./testing/cacheStorage";
import { createWorkerHost } from "./workerHost";
import { fakeDetectorModel, noDetectorModel } from "./testing/detectorModel";
import type { EngineLoader, HostPort } from "./workerHost";
import type { WorkerMessage } from "./workerProtocol";

const SPEC = engineSpec("moonshine-base");
const ASSET_BASE = "https://chat.test/assets/voice/";

class FakePort implements HostPort {
  readonly messages: WorkerMessage[] = [];
  postMessage(message: WorkerMessage): void {
    this.messages.push(message);
  }
  types(): string[] {
    return this.messages.map((message) => message.type);
  }
}

/** A download that answers every file at once, reporting one progress step per file. */
function instantDownload(spec: EngineSpec, files: readonly PinnedFile[], options: DownloadOptions = {}) {
  const total = files.reduce((sum, file) => sum + file.bytes, 0);
  let loaded = 0;
  const map = new Map<string, ArrayBuffer>();
  for (const file of files) {
    loaded += file.bytes;
    options.onProgress?.(loaded, total);
    map.set(file.path, new ArrayBuffer(1));
  }
  return Promise.resolve(map);
}

function recordingStore(): PinnedFileStore & { pruned: [string, string[]][] } {
  const pruned: [string, string[]][] = [];
  return {
    pruned,
    has: async () => false,
    read: async () => null,
    write: async () => undefined,
    prune: async (prefix, keep) => void pruned.push([prefix, [...keep].sort()]),
  };
}

/** Hugging Face as a download sees it: each pinned file of ``spec`` answered as bytes of its pinned size, a
 *  digest that gives bytes of a pinned size that file's pinned hash, and every URL fetched, in order. The real
 *  download runs over them, store and all. */
function fakeHuggingFace(spec: EngineSpec) {
  const fetched: string[] = [];
  const bySize = new Map(spec.files.map((file) => [file.bytes, file]));
  const fetchFile = async (url: string): Promise<Response> => {
    fetched.push(url);
    const file = spec.files.find((candidate) => pinnedFileUrl(spec, candidate) === url);
    return file === undefined ? new Response(null, { status: 404 }) : new Response(new Uint8Array(file.bytes));
  };
  const digest = async (data: ArrayBuffer): Promise<ArrayBuffer> => {
    const hex = bySize.get(data.byteLength)?.sha256 ?? "00".repeat(32);
    return new Uint8Array(hex.match(/../g)!.map((pair) => parseInt(pair, 16))).buffer;
  };
  const download: typeof downloadPinnedFiles = (downloadSpec, files, options = {}) =>
    downloadPinnedFiles(downloadSpec, files, { ...options, fetch: fetchFile, digest });
  return { fetched, download };
}

/** Moonshine Base's full-precision weights (251 MB), which a browser that ran the engine on WebGPU still keeps and
 *  the registry no longer pins. */
const FULL_PRECISION_PATHS = ["onnx/encoder_model.onnx", "onnx/decoder_model_merged.onnx"];

/** The engine's weights, as against its configuration and tokenizer. */
function isWeights(file: PinnedFile): boolean {
  return file.path.startsWith("onnx/");
}

function fakeEngine(
  transcribe = async (): Promise<TranscriptionResult> => ({ text: "words", words: null }),
): SpeechEngine {
  return { transcribe, dispose: vi.fn(async () => undefined) };
}

/** Let the host's promise chains run; the timers are fake, so this never waits on one. */
async function settled(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("the engine worker host", () => {
  it("gets the engine's files through the store, loads them, prunes the store to them, and tells every port", async () => {
    const loadEngine = vi.fn<EngineLoader>(async () => fakeEngine());
    const store = recordingStore();
    const download = vi.fn(instantDownload);
    const host = createWorkerHost({ loadDetectorModel: noDetectorModel, loadEngine, download, store });
    const first = new FakePort();
    const second = new FakePort();
    const handleFirst = host.connect(first);
    host.connect(second);
    await handleFirst({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(loadEngine).toHaveBeenCalledTimes(1);
    const [spec, files, options] = loadEngine.mock.calls[0];
    expect(spec).toBe(SPEC);
    expect([...files.keys()]).toEqual(SPEC.files.map((file) => file.path));
    expect(options).toEqual({ assetBase: ASSET_BASE });
    expect(download.mock.calls[0][2]?.store).toBe(store);
    expect(store.pruned).toEqual([
      [
        `https://huggingface.co/${SPEC.repo}/`,
        SPEC.files.map((file) => `https://huggingface.co/${SPEC.repo}/resolve/${SPEC.commit}/${file.path}`).sort(),
      ],
    ]);
    expect(first.messages[first.messages.length - 1]).toEqual({ type: "ready", engineId: SPEC.id });
    expect(first.types().filter((type) => type === "progress").length).toBe(SPEC.files.length);
    // The engine's load, which reports no progress, is announced once the download is over.
    expect(first.types().slice(-2)).toEqual(["loading", "ready"]);
    expect(second.types()).toEqual(first.types());
  });

  it("downloads Moonshine Base's 8-bit weights, 66.9 MB, and Moonshine Tiny's, 32 MB", async () => {
    for (const [engineId, totalBytes] of [
      ["moonshine-base", 66_910_619],
      ["moonshine-tiny", 32_079_632],
    ] as const) {
      const loadEngine = vi.fn<EngineLoader>(async () => fakeEngine());
      const host = createWorkerHost({
        loadDetectorModel: noDetectorModel,
        loadEngine,
        download: instantDownload,
        store: recordingStore(),
      });
      const port = new FakePort();
      await host.connect(port)({ type: "load", engineId, assetBase: ASSET_BASE });
      const progress = port.messages.filter((message) => message.type === "progress");
      expect(progress[progress.length - 1]).toEqual({ type: "progress", loadedBytes: totalBytes, totalBytes });
      expect([...loadEngine.mock.calls[0][1].keys()]).toContain("onnx/decoder_model_merged_quantized.onnx");
    }
  });

  it("drops the full-precision files a browser kept before the update on its first load, and downloads the 8-bit files once", async () => {
    const { storage, entries } = fakeCacheStorage();
    const store = cacheStorageFileStore(storage);
    for (const file of SPEC.files.filter((each) => !isWeights(each))) {
      await store.write(pinnedFileUrl(SPEC, file), new Uint8Array(file.bytes).buffer);
    }
    const fullPrecisionUrls = FULL_PRECISION_PATHS.map((path) => pinnedFileUrl(SPEC, { path, sha256: "", bytes: 1 }));
    for (const url of fullPrecisionUrls) await store.write(url, new ArrayBuffer(1));

    const huggingFace = fakeHuggingFace(SPEC);
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine: async () => fakeEngine(),
      download: huggingFace.download,
      store,
    });
    const port = new FakePort();
    await host.connect(port)({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(port.messages[port.messages.length - 1]).toEqual({ type: "ready", engineId: SPEC.id });
    // The configuration and tokenizer were kept and check out; only the 8-bit weights come down.
    expect(huggingFace.fetched).toEqual(SPEC.files.filter(isWeights).map((file) => pinnedFileUrl(SPEC, file)));
    expect([...entries.keys()].sort()).toEqual(SPEC.files.map((file) => pinnedFileUrl(SPEC, file)).sort());

    // The next launch's worker finds every file kept, and downloads nothing.
    const relaunched = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine: async () => fakeEngine(),
      download: huggingFace.download,
      store,
    });
    await relaunched.connect(new FakePort())({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(huggingFace.fetched.length).toBe(SPEC.files.filter(isWeights).length);
  });

  it("keeps every file a load downloaded, so a load that fails once the files are down downloads nothing again", async () => {
    const { storage, entries } = fakeCacheStorage();
    const store = cacheStorageFileStore(storage);
    const huggingFace = fakeHuggingFace(SPEC);
    const loadEngine = vi.fn<EngineLoader>(async () => {
      throw new Error("the engine ran out of memory");
    });
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine,
      download: huggingFace.download,
      store,
    });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(port.messages[port.messages.length - 1]).toEqual({
      type: "load-error",
      message: "the engine ran out of memory",
      filePath: null,
    });
    expect(huggingFace.fetched.length).toBe(SPEC.files.length);
    expect([...entries.keys()].sort()).toEqual([...huggingFace.fetched].sort());

    loadEngine.mockImplementation(async () => fakeEngine());
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(port.messages[port.messages.length - 1]).toEqual({ type: "ready", engineId: SPEC.id });
    expect(huggingFace.fetched.length).toBe(SPEC.files.length);
  });

  it("tells every port a download that could not be trusted, naming the file", async () => {
    const badFile = SPEC.files.filter(isWeights)[0];
    const loadEngine = vi.fn<EngineLoader>();
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine,
      download: async () => {
        throw new ModelDownloadError(badFile, `${badFile.path} does not match its pinned SHA-256`);
      },
    });
    const port = new FakePort();
    await host.connect(port)({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(port.messages).toEqual([
      { type: "hello", loaded: null },
      { type: "load-error", message: `${badFile.path} does not match its pinned SHA-256`, filePath: badFile.path },
    ]);
    expect(loadEngine).not.toHaveBeenCalled();
  });

  it("tells a port what it holds as the port connects, and tells no other port", async () => {
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine: async () => fakeEngine(),
      download: instantDownload,
      store: recordingStore(),
    });
    const first = new FakePort();
    const handleFirst = host.connect(first);
    expect(first.messages).toEqual([{ type: "hello", loaded: null }]);
    await handleFirst({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    first.messages.length = 0;
    const later = new FakePort();
    host.connect(later);
    expect(later.messages).toEqual([{ type: "hello", loaded: { engineId: SPEC.id } }]);
    expect(first.messages).toEqual([]);
  });

  it("answers a later load of the loaded engine at once, without downloading again", async () => {
    const loadEngine = vi.fn<EngineLoader>(async () => fakeEngine());
    const download = vi.fn(instantDownload);
    const host = createWorkerHost({ loadDetectorModel: noDetectorModel, loadEngine, download });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    const later = new FakePort();
    await host.connect(later)({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(download).toHaveBeenCalledTimes(1);
    expect(later.messages).toEqual([
      { type: "hello", loaded: { engineId: SPEC.id } },
      { type: "ready", engineId: SPEC.id },
    ]);
  });

  it("transcribes one job at a time in arrival order across ports, answering each port its own", async () => {
    const pending: ((text: string) => void)[] = [];
    const engine = fakeEngine(
      () =>
        new Promise((resolve) => {
          pending.push((text) => resolve({ text, words: null }));
        }),
    );
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine: async () => engine,
      download: instantDownload,
    });
    const first = new FakePort();
    const second = new FakePort();
    const handleFirst = host.connect(first);
    const handleSecond = host.connect(second);
    await handleFirst({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    first.messages.length = 0;
    second.messages.length = 0;
    const jobOne = handleFirst({ type: "transcribe", id: 1, audio: new Float32Array(16).buffer });
    const jobTwo = handleSecond({ type: "transcribe", id: 7, audio: new Float32Array(16).buffer });
    await settled();
    expect(pending.length).toBe(1);
    pending[0]("one");
    await jobOne;
    await settled();
    expect(pending.length).toBe(2);
    pending[1]("two");
    await jobTwo;
    expect(first.messages).toEqual([{ type: "result", id: 1, text: "one", words: null }]);
    expect(second.messages).toEqual([{ type: "result", id: 7, text: "two", words: null }]);
  });

  it("answers a transcription before any load, and one that fails, with an error", async () => {
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine: async () =>
        fakeEngine(async () => {
          throw new Error("decoder exploded");
        }),
      download: instantDownload,
    });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "transcribe", id: 1, audio: new Float32Array(16).buffer });
    expect(port.messages).toEqual([
      { type: "hello", loaded: null },
      { type: "transcribe-error", id: 1, message: "The speech engine is not loaded" },
    ]);
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    port.messages.length = 0;
    await handle({ type: "transcribe", id: 2, audio: new Float32Array(16).buffer });
    expect(port.messages).toEqual([{ type: "transcribe-error", id: 2, message: "decoder exploded" }]);
  });

  it("keeps the engine loaded however long it sits, so the next dictation starts at once", async () => {
    const engine = fakeEngine();
    const download = vi.fn(instantDownload);
    const host = createWorkerHost({
      loadDetectorModel: noDetectorModel,
      loadEngine: async () => engine,
      download,
      store: recordingStore(),
    });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    await vi.advanceTimersByTimeAsync(60 * 60 * 1000);
    expect(engine.dispose).not.toHaveBeenCalled();
    expect(port.types()).not.toContain("unloaded");
    port.messages.length = 0;
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    expect(download).toHaveBeenCalledTimes(1);
    expect(port.messages).toEqual([{ type: "ready", engineId: SPEC.id }]);
  });
});

function frameOf(probability: number): ArrayBuffer {
  const frame = new Float32Array(512);
  frame[0] = probability;
  return frame.buffer;
}

describe("the engine worker host's voice detectors", () => {
  it("loads the detector's model once, for every port, and scores each detector's frames on its own state", async () => {
    const model = fakeDetectorModel();
    const loadDetectorModel = vi.fn(async () => model);
    const host = createWorkerHost({ loadEngine: async () => fakeEngine(), loadDetectorModel });
    const first = new FakePort();
    const second = new FakePort();
    const handleFirst = host.connect(first);
    const handleSecond = host.connect(second);
    await Promise.all([
      handleFirst({ type: "detector-open", id: 1, assetBase: ASSET_BASE }),
      handleSecond({ type: "detector-open", id: 1, assetBase: ASSET_BASE }),
    ]);
    expect(loadDetectorModel).toHaveBeenCalledTimes(1);
    expect(loadDetectorModel).toHaveBeenCalledWith(ASSET_BASE);
    await handleFirst({ type: "detector-score", id: 2, detectorId: 1, frame: frameOf(0.75) });
    await handleFirst({ type: "detector-score", id: 3, detectorId: 1, frame: frameOf(0.25) });
    await handleSecond({ type: "detector-score", id: 2, detectorId: 1, frame: frameOf(0.5) });
    expect(first.messages.slice(1)).toEqual([
      { type: "detector-result", id: 1, speechProbability: null },
      { type: "detector-result", id: 2, speechProbability: 0.75 },
      { type: "detector-result", id: 3, speechProbability: 0.25 },
    ]);
    expect(second.messages.slice(1)).toEqual([
      { type: "detector-result", id: 1, speechProbability: null },
      { type: "detector-result", id: 2, speechProbability: 0.5 },
    ]);
    expect(model.states.map((state) => state.frames)).toEqual([2, 1]);
  });

  it("scores frames while a transcription is still running, rather than behind it", async () => {
    let finishTranscription: () => void = () => undefined;
    const engine = fakeEngine(
      () =>
        new Promise<TranscriptionResult>((resolve) => {
          finishTranscription = () => resolve({ text: "words", words: null });
        }),
    );
    const host = createWorkerHost({
      loadEngine: async () => engine,
      loadDetectorModel: async () => fakeDetectorModel(),
      download: instantDownload,
      store: recordingStore(),
    });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "load", engineId: SPEC.id, assetBase: ASSET_BASE });
    await handle({ type: "detector-open", id: 1, assetBase: ASSET_BASE });
    const transcription = handle({ type: "transcribe", id: 2, audio: new Float32Array(16).buffer });
    await handle({ type: "detector-score", id: 3, detectorId: 1, frame: frameOf(0.5) });
    expect(port.messages).toContainEqual({ type: "detector-result", id: 3, speechProbability: 0.5 });
    expect(port.types()).not.toContain("result");
    finishTranscription();
    await transcription;
    expect(port.types()).toContain("result");
  });

  it("starts a detector's state afresh on reset, and refuses a closed detector's frames", async () => {
    const model = fakeDetectorModel();
    const host = createWorkerHost({ loadEngine: async () => fakeEngine(), loadDetectorModel: async () => model });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "detector-open", id: 1, assetBase: ASSET_BASE });
    await handle({ type: "detector-score", id: 2, detectorId: 1, frame: frameOf(0.5) });
    await handle({ type: "detector-reset", detectorId: 1 });
    await handle({ type: "detector-score", id: 3, detectorId: 1, frame: frameOf(0.5) });
    expect(model.states.map((state) => state.frames)).toEqual([1, 1]);
    await handle({ type: "detector-close", detectorId: 1 });
    port.messages.length = 0;
    await handle({ type: "detector-score", id: 4, detectorId: 1, frame: frameOf(0.5) });
    expect(port.messages).toEqual([{ type: "detector-error", id: 4, message: "The voice detector is not open" }]);
  });

  it("tells a port its detector's model could not load, and tries again for the next detector", async () => {
    const loadDetectorModel = vi
      .fn<(assetBase: string) => Promise<ReturnType<typeof fakeDetectorModel>>>()
      .mockRejectedValueOnce(new Error("silero_vad_v5.onnx: 404"))
      .mockResolvedValue(fakeDetectorModel());
    const host = createWorkerHost({ loadEngine: async () => fakeEngine(), loadDetectorModel });
    const port = new FakePort();
    const handle = host.connect(port);
    await handle({ type: "detector-open", id: 1, assetBase: ASSET_BASE });
    await settled();
    await handle({ type: "detector-open", id: 2, assetBase: ASSET_BASE });
    expect(port.messages.slice(1)).toEqual([
      { type: "detector-error", id: 1, message: expect.stringContaining("silero_vad_v5.onnx: 404") },
      { type: "detector-result", id: 2, speechProbability: null },
    ]);
  });
});
