/**
 * A cap on the address space the speech runtime's WebAssembly memory reserves. The onnxruntime build the engine
 * worker loads (the speech model and the voice detector both run on it) creates a shared memory with a 4 GB maximum,
 * and a shared memory reserves its whole maximum up front. iOS gives a page little address space and frees a
 * reloaded page's reservations late, so a few of them fail the next with "RangeError: Out of memory". A module that
 * imports its memory accepts one with a smaller maximum, so the realm that loads a runtime has its shared memories
 * made with ``maxPages`` at most; the speech models need far less.
 */

/** 1 GB in 64 KiB WebAssembly pages. */
export const WASM_MEMORY_MAX_PAGES = 16384;

interface WasmMemoryScope {
  WebAssembly: { Memory: typeof WebAssembly.Memory };
}

const capped = new WeakSet<object>();

export function capSharedWasmMemory(
  scope: WasmMemoryScope = globalThis as unknown as WasmMemoryScope,
  maxPages: number = WASM_MEMORY_MAX_PAGES,
): void {
  const Original = scope.WebAssembly.Memory;
  if (capped.has(Original)) return;
  function CappedMemory(descriptor: WebAssembly.MemoryDescriptor): WebAssembly.Memory {
    const isCappable =
      descriptor.shared === true &&
      descriptor.maximum !== undefined &&
      descriptor.maximum > maxPages &&
      descriptor.initial <= maxPages;
    return new Original(isCappable ? { ...descriptor, maximum: maxPages } : descriptor);
  }
  CappedMemory.prototype = Original.prototype;
  const replacement = CappedMemory as unknown as typeof WebAssembly.Memory;
  capped.add(replacement);
  scope.WebAssembly.Memory = replacement;
}
