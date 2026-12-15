import { describe, expect, it } from "vitest";
import { WASM_MEMORY_MAX_PAGES, capSharedWasmMemory } from "./wasmMemory";

/** A module that imports ``a.a``: a shared memory of 256 pages at least and 65536 (4 GB) at most, as the
 *  onnxruntime builds dictation loads declare it. */
const IMPORTS_A_4GB_SHARED_MEMORY = new Uint8Array([
  0x00,
  0x61,
  0x73,
  0x6d,
  0x01,
  0x00,
  0x00,
  0x00, // magic, version
  0x02,
  0x0c,
  0x01, // import section, 12 bytes, one import
  0x01,
  0x61,
  0x01,
  0x61, // "a" "a"
  0x02,
  0x03,
  0x80,
  0x02,
  0x80,
  0x80,
  0x04, // memory, shared with a maximum, 256 pages, 65536 pages
]);

function freshScope(): { WebAssembly: { Memory: typeof WebAssembly.Memory } } {
  return { WebAssembly: { Memory: WebAssembly.Memory } };
}

describe("the cap on the speech runtimes' memory reservations", () => {
  it("makes a shared memory asking for 4 GB with the capped maximum instead, which the runtime's module accepts", async () => {
    const scope = freshScope();
    capSharedWasmMemory(scope);
    const memory = new scope.WebAssembly.Memory({ initial: 256, maximum: 65536, shared: true });
    expect(memory).toBeInstanceOf(WebAssembly.Memory);
    const instance = await WebAssembly.instantiate(IMPORTS_A_4GB_SHARED_MEMORY, { a: { a: memory } });
    expect(instance.instance).toBeInstanceOf(WebAssembly.Instance);
    expect(() => memory.grow(WASM_MEMORY_MAX_PAGES - 256)).not.toThrow();
    expect(() => memory.grow(1)).toThrow(RangeError);
  });

  it("leaves alone a memory that is not shared, already fits, or starts above the cap", () => {
    const made: WebAssembly.MemoryDescriptor[] = [];
    const scope = {
      WebAssembly: {
        Memory: function (descriptor: WebAssembly.MemoryDescriptor) {
          made.push(descriptor);
        } as unknown as typeof WebAssembly.Memory,
      },
    };
    capSharedWasmMemory(scope, 100);
    const unshared = { initial: 1, maximum: 65536 };
    const fits = { initial: 1, maximum: 50, shared: true };
    const above = { initial: 200, maximum: 65536, shared: true };
    for (const descriptor of [unshared, fits, above]) new scope.WebAssembly.Memory(descriptor);
    expect(made).toEqual([unshared, fits, above]);
  });

  it("caps a realm once, however many runtimes load in it", () => {
    const scope = freshScope();
    capSharedWasmMemory(scope);
    const once = scope.WebAssembly.Memory;
    capSharedWasmMemory(scope);
    expect(scope.WebAssembly.Memory).toBe(once);
  });
});
