/**
 * The library as a bundler leaves it. A test of the source cannot see what a build takes out, and the chat's build
 * once took out the two calls by which a port to an app's speech service hands on what it hears (see
 * ``MadeEnginePort`` in ``workerClient.ts``): the service answered, and the page heard nothing. So these tests
 * build the library with the bundler the chat's frontend uses, set as that build sets it, and drive what comes out.
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { build } from "vite";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { StudioVoiceRequest } from "./studioBridge";
import type { PageDictationOptions } from "./support";
import type * as PortsEntry from "./testing/asBuiltPorts";
import type * as SpeechModelsEntry from "./testing/asBuiltSpeechModels";
import { fakeStudioBridge } from "./testing/studioBridge";
import type { WorkerMessage } from "./workerProtocol";

const SRC = path.dirname(fileURLToPath(import.meta.url));
const REQUEST: StudioVoiceRequest = {
  protocol: 1,
  engine: { id: "moonshine-base", repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" },
};
const OPTIONS: PageDictationOptions = { engineId: "moonshine-base", assetBase: "https://chat.test/assets/voice/" };

let outDir = "";

/**
 * Build ``entry``, and answer a way to import what the build made of it: afresh for each ``page`` named, since a
 * built module keeps what is one for its page, and each test is a page of its own. The settings are the ones that
 * bear on the library in the chat's own build (``apps/chat/frontend/vite.config.ts``): the same Vite, with its
 * tree-shaking and its minifier as they come, a production build, and module workers. An entry's exports are kept,
 * which a page's build has no need of, so that there is something to import.
 */
async function buildEntry<Exports>(entry: string): Promise<(page: string) => Promise<Exports>> {
  const built = await build({
    configFile: false,
    logLevel: "silent",
    root: path.dirname(SRC),
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    // The worker is bundled apart from the page and is not what is under test, so the megabytes of speech
    // runtime it carries are left out of it.
    worker: { format: "es", rollupOptions: { external: [/^@huggingface\/transformers/] } },
    build: { write: false, rollupOptions: { input: entry, preserveEntrySignatures: "strict" } },
  });
  const files = (Array.isArray(built) ? built : [built]).flatMap((output) =>
    "output" in output ? output.output : [],
  );
  const chunk = files.find((file) => file.type === "chunk" && file.isEntry);
  if (chunk === undefined || chunk.type !== "chunk") throw new Error(`The build of ${entry} made no entry chunk`);
  const file = path.join(outDir, `${path.basename(entry, ".ts")}.mjs`);
  fs.writeFileSync(file, chunk.code);
  return async (page) => (await import(/* @vite-ignore */ `${pathToFileURL(file).href}?page=${page}`)) as Exports;
}

/** Let everything a settled promise sets off run. */
function settled(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** The SharedWorker a page would be given, for the test to speak as. */
class FakeSharedWorker {
  static readonly made: FakeSharedWorker[] = [];
  readonly port = {
    postMessage: vi.fn(),
    start: vi.fn(),
    onmessage: null as ((event: unknown) => void) | null,
    onmessageerror: null as ((event: unknown) => void) | null,
  };
  onerror: ((event: unknown) => void) | null = null;
  constructor() {
    FakeSharedWorker.made.push(this);
  }
}

beforeAll(() => {
  outDir = fs.mkdtempSync(path.join(os.tmpdir(), "workspace-voice-as-built-"));
});

afterAll(() => {
  fs.rmSync(outDir, { recursive: true, force: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the library's own ports, as built", () => {
  let ports: typeof PortsEntry;

  beforeAll(async () => {
    const load = await buildEntry<typeof PortsEntry>(path.join(SRC, "testing/asBuiltPorts.ts"));
    ports = await load("ports");
  }, 60_000);

  it("hand what an app's speech service says, and the end of its connection, to the handlers put on the port", async () => {
    const studio = fakeStudioBridge();
    const { openPort } = await ports.studioPortSource(studio.bridge, REQUEST);
    const port = openPort("moonshine-base");
    const heard: WorkerMessage[] = [];
    const errors: string[] = [];
    port.onmessage = (event) => void heard.push(event.data);
    port.onerror = (event) => void errors.push(event.message);
    await settled();
    studio.connection().accept();
    await settled();
    studio.connection().say({ type: "hello", loaded: null });
    expect(heard).toEqual([{ type: "hello", loaded: null }]);
    studio.connection().close("service_exited");
    expect(errors).toEqual(["The speech service closed the connection (service_exited)"]);
  });

  it("hand what the workspace's shared worker says, and its failures, to the handlers put on the port", async () => {
    vi.stubGlobal("SharedWorker", FakeSharedWorker);
    const { openPort } = await ports.workerPortSource();
    const port = openPort("moonshine-base");
    const heard: WorkerMessage[] = [];
    const unreadable: unknown[] = [];
    const errors: string[] = [];
    port.onmessage = (event) => void heard.push(event.data);
    port.onmessageerror = (event) => void unreadable.push(event);
    port.onerror = (event) => void errors.push(event.message);
    const worker = FakeSharedWorker.made[FakeSharedWorker.made.length - 1];
    worker.port.onmessage?.({ data: { type: "hello", loaded: null } });
    expect(heard).toEqual([{ type: "hello", loaded: null }]);
    worker.port.onmessageerror?.({ data: null });
    expect(unreadable).toEqual([{ data: null }]);
    worker.onerror?.({ message: "the worker's script would not load" });
    expect(errors).toEqual(["the worker's script would not load"]);
  });
});

describe("the page's speech models, as built", () => {
  let loadPage: (page: string) => Promise<typeof SpeechModelsEntry>;

  beforeAll(async () => {
    loadPage = await buildEntry<typeof SpeechModelsEntry>(path.join(SRC, "testing/asBuiltSpeechModels.ts"));
  }, 60_000);

  it("load a model through the engine of an app whose bridge is on the window above the page, hear it go, and let go on leaving", async () => {
    const studio = fakeStudioBridge();
    studio.describeAs({ offered: true, protocol: 1, isLoaded: false, downloadBytes: 0 });
    // As the app leaves a chat page: no bridge on the page's own window, and one on its parent's.
    const root: Record<string, unknown> = { imbueStudioVoice: studio.bridge };
    root.parent = root;
    vi.stubGlobal("parent", root);
    const listeners: [string, () => void][] = [];
    vi.stubGlobal("addEventListener", (type: string, listener: () => void) => void listeners.push([type, listener]));
    vi.stubGlobal("BroadcastChannel", undefined);
    const page = await loadPage("in-the-app");
    const models = page.getSpeechModels();
    const loadState = () => page.getVoiceQueryClient().getQueryState(models.loadQueryOptions(OPTIONS).queryKey);
    /** The app's service answers the page's newest connection, and loads the model on it. */
    const serve = async (): Promise<void> => {
      await settled();
      studio.connection().accept();
      await settled();
      studio.connection().say({ type: "hello", loaded: null });
      studio.connection().say({ type: "ready", engineId: OPTIONS.engineId });
      await settled();
    };

    void models.request(OPTIONS);
    await serve();
    expect(studio.connects.length).toBe(1);
    expect(studio.connection().posted).toEqual([{ type: "load", ...OPTIONS }]);
    // The page heard the service: what it said reached the port's handler, the client, and the cache.
    expect(loadState()).toMatchObject({
      status: "success",
      fetchStatus: "idle",
      data: { engineId: OPTIONS.engineId },
    });
    // And hears it go: the end of the connection reaches them too.
    studio.connection().close("service_exited");
    await settled();
    expect(loadState()?.data).toBeUndefined();

    // The page's frame is taken out of the document: the connection its parent's window holds is closed.
    void models.request(OPTIONS);
    await serve();
    expect(studio.connects.length).toBe(2);
    expect(studio.connection().isClosedByPage).toBe(false);
    for (const [type, listener] of listeners) if (type === "pagehide") listener();
    expect(studio.connection().isClosedByPage).toBe(true);
  });

  it("load a model in the workspace's shared worker, and hear the worker fail, where no app offers an engine", async () => {
    vi.stubGlobal("SharedWorker", FakeSharedWorker);
    vi.stubGlobal("BroadcastChannel", undefined);
    const page = await loadPage("in-a-browser");
    const models = page.getSpeechModels();
    const loadState = () => page.getVoiceQueryClient().getQueryState(models.loadQueryOptions(OPTIONS).queryKey);

    void models.request(OPTIONS);
    await settled();
    const worker = FakeSharedWorker.made[FakeSharedWorker.made.length - 1];
    expect(worker.port.postMessage).toHaveBeenCalledWith({ type: "load", ...OPTIONS }, []);
    worker.port.onmessage?.({ data: { type: "hello", loaded: null } });
    worker.port.onmessage?.({ data: { type: "ready", engineId: OPTIONS.engineId } });
    await settled();
    expect(loadState()).toMatchObject({ status: "success", fetchStatus: "idle" });
    worker.onerror?.({ message: "the worker crashed" });
    await settled();
    expect(loadState()?.data).toBeUndefined();
  });
});
