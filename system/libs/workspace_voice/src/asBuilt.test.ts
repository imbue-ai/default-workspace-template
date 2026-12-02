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
import type * as PortsEntry from "./testing/asBuiltPorts";
import { fakeStudioBridge } from "./testing/studioBridge";
import type { WorkerMessage } from "./workerProtocol";

const SRC = path.dirname(fileURLToPath(import.meta.url));
const REQUEST: StudioVoiceRequest = {
  protocol: 1,
  engine: { id: "moonshine-base", repo: "onnx-community/moonshine-base-ONNX", commit: "b1e9b6aa" },
};

let outDir = "";

/**
 * Build ``entry`` and import what the build made of it. The settings are the ones that bear on the library in the
 * chat's own build (``apps/chat/frontend/vite.config.ts``): the same Vite, with its tree-shaking and its minifier
 * as they come, a production build, and module workers. An entry's exports are kept, which a page's build has no
 * need of, so that there is something to import.
 */
async function importAsBuilt<Exports>(entry: string): Promise<Exports> {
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
  return (await import(/* @vite-ignore */ pathToFileURL(file).href)) as Exports;
}

async function settled(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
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
    ports = await importAsBuilt<typeof PortsEntry>(path.join(SRC, "testing/asBuiltPorts.ts"));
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
