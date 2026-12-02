import { describe, expect, it } from "vitest";
import { probeEngineDownload } from "./downloadProbe";
import { engineSpec, pinnedFileUrl } from "./engines";
import type { PinnedFileStore } from "./fileStore";

const SPEC = engineSpec("moonshine-base");
const OPTIONS = { engineId: SPEC.id, assetBase: "https://chat.test/assets/voice/" };
const URLS = SPEC.files.map((file) => pinnedFileUrl(SPEC, file));

/** A store that says it keeps exactly ``urls``, and records what it was asked for. */
function storeKeeping(urls: Iterable<string>): PinnedFileStore & { asked: string[] } {
  const kept = new Set(urls);
  const asked: string[] = [];
  return {
    asked,
    has: async (url) => {
      asked.push(url);
      return kept.has(url);
    },
    read: async () => null,
    write: async () => undefined,
    prune: async () => undefined,
  };
}

describe("probeEngineDownload", () => {
  it("finds the engine downloaded when the store keeps every one of its 8-bit files, and sizes them", async () => {
    const store = storeKeeping(URLS);
    expect(await probeEngineDownload(OPTIONS, { store })).toEqual({ isDownloaded: true, totalBytes: 66_910_619 });
    expect(store.asked.sort()).toEqual([...URLS].sort());
  });

  it("finds it not downloaded when one file is missing, and sizes the download a first load is", async () => {
    const [, ...allButFirst] = URLS;
    expect(await probeEngineDownload(OPTIONS, { store: storeKeeping(allButFirst) })).toEqual({
      isDownloaded: false,
      totalBytes: 66_910_619,
    });
  });

  it("finds it not downloaded where the browser keeps only the full-precision files from before the update", async () => {
    const fullPrecision = ["onnx/encoder_model.onnx", "onnx/decoder_model_merged.onnx"].map((path) =>
      pinnedFileUrl(SPEC, { path, sha256: "", bytes: 1 }),
    );
    const keptBefore = [...URLS.filter((url) => !url.includes("/onnx/")), ...fullPrecision];
    const probe = await probeEngineDownload(OPTIONS, { store: storeKeeping(keptBefore) });
    expect(probe).toEqual({ isDownloaded: false, totalBytes: 66_910_619 });
  });

  it("sizes Moonshine Tiny, a touch device's engine, at its own 8-bit files", async () => {
    const tiny = engineSpec("moonshine-tiny");
    const probe = await probeEngineDownload({ ...OPTIONS, engineId: tiny.id }, { store: storeKeeping([]) });
    expect(probe).toEqual({ isDownloaded: false, totalBytes: 32_079_632 });
  });
});
