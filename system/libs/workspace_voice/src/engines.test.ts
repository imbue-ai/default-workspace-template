import { describe, expect, it } from "vitest";
import {
  ENGINES,
  EngineRegistryError,
  defaultEngineId,
  engineBytes,
  engineSpec,
  engineWindowSeconds,
  maxTokensFor,
  parseEngineRegistry,
  pinnedFileUrl,
} from "./engines";

/** A mutable copy of the registered engine ``id``, as the registry file would spell it. */
function copyOfEngine(id: string) {
  return JSON.parse(JSON.stringify(engineSpec(id)));
}

/** A registry of ``engine`` alone, the default on every kind of device. */
function registryOf(engine: { id: string }) {
  return { engines: [engine], defaults: { desktop: engine.id, touch: engine.id } };
}

describe("the engine registry", () => {
  it("offers Moonshine Base on a desktop and Moonshine Tiny on a touch device", () => {
    expect(defaultEngineId("desktop")).toBe("moonshine-base");
    expect(defaultEngineId("touch")).toBe("moonshine-tiny");
    for (const deviceClass of ["desktop", "touch"] as const) {
      const spec = engineSpec(defaultEngineId(deviceClass));
      expect(spec.devices).toContain(deviceClass);
      expect(spec.runtime).toBe("transformers-js");
    }
  });

  it("pins only each engine's 8-bit weights: 66.9 MB for Moonshine Base and 32 MB for Moonshine Tiny", () => {
    // The spec's D10: the full-precision weights (251 MB for Base) are not downloaded.
    expect(engineBytes(engineSpec("moonshine-base"))).toBe(66_910_619);
    expect(engineBytes(engineSpec("moonshine-tiny"))).toBe(32_079_632);
    for (const spec of ENGINES) {
      expect(spec.dtype).toBe("q8");
      expect(spec.files.map((file) => file.path)).toEqual([
        "config.json",
        "generation_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "preprocessor_config.json",
        "onnx/encoder_model_quantized.onnx",
        "onnx/decoder_model_merged_quantized.onnx",
      ]);
    }
  });

  it("names every file of every engine at the engine's commit, never at a branch", () => {
    expect(ENGINES.map((spec) => spec.repo)).toEqual([
      "onnx-community/moonshine-base-ONNX",
      "onnx-community/moonshine-tiny-ONNX",
    ]);
    for (const spec of ENGINES) {
      for (const file of spec.files) {
        expect(pinnedFileUrl(spec, file)).toBe(
          `https://huggingface.co/${spec.repo}/resolve/${spec.commit}/${file.path}`,
        );
        expect(file.sha256).toMatch(/^[0-9a-f]{64}$/);
      }
    }
  });

  it("sizes the streaming window from the engine's call limit", () => {
    expect(engineWindowSeconds(engineSpec("moonshine-base"))).toEqual({ softCapSeconds: 20, hardCapSeconds: 30 });
  });

  it("caps the decoder generously for short audio and in proportion for long audio", () => {
    const spec = engineSpec("moonshine-base");
    expect(maxTokensFor(spec, 0.4)).toBe(16);
    expect(maxTokensFor(spec, 10)).toBe(75);
    expect(maxTokensFor({ ...spec, maxTokensPerSecond: null }, 10)).toBeNull();
  });

  it("refuses a registry that pins a file loosely", () => {
    const engine = copyOfEngine("moonshine-base");
    engine.commit = "main";
    expect(() => parseEngineRegistry(registryOf(engine))).toThrow(EngineRegistryError);
    const other = copyOfEngine("moonshine-base");
    other.files[0].sha256 = "abc";
    expect(() => parseEngineRegistry(registryOf(other))).toThrow(/sha256/);
  });

  it("refuses a registry that names one file twice", () => {
    const engine = copyOfEngine("moonshine-base");
    engine.files.push({ ...engine.files[0] });
    expect(() => parseEngineRegistry(registryOf(engine))).toThrow(/twice/);
  });

  it("refuses a registry that pins weights other than 8-bit ones", () => {
    const engine = copyOfEngine("moonshine-base");
    engine.dtype = "fp32";
    expect(() => parseEngineRegistry(registryOf(engine))).toThrow(/dtype/);
  });

  it("refuses a registry whose default for a kind of device is missing, unregistered, or not offered there", () => {
    const engine = copyOfEngine("moonshine-base");
    expect(() => parseEngineRegistry({ engines: [engine] })).toThrow(/defaults/);
    expect(() => parseEngineRegistry({ engines: [engine], defaults: { desktop: engine.id } })).toThrow(
      /defaults\.touch/,
    );
    expect(() =>
      parseEngineRegistry({ engines: [engine], defaults: { desktop: engine.id, touch: "moonshine-huge" } }),
    ).toThrow(/moonshine-huge/);
    engine.devices = ["desktop"];
    expect(() => parseEngineRegistry(registryOf(engine))).toThrow(/not offered on touch/);
  });

  it("refuses an unknown engine id", () => {
    expect(() => engineSpec("nope")).toThrow(EngineRegistryError);
  });
});
