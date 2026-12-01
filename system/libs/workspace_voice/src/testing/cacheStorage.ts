/**
 * A Cache Storage for tests: one cache, kept in a map, behind the part of the Cache API the file store uses
 * (``fileStore.ts``), so a test runs the real store over it.
 */

import type { CacheLike, CacheStorageLike } from "../fileStore";

/** ``failPut`` makes every put fail as a full disk would. */
export function fakeCacheStorage(options: { failPut?: boolean } = {}) {
  const entries = new Map<string, Uint8Array>();
  const opened: string[] = [];
  const cache: CacheLike = {
    async match(url) {
      const bytes = entries.get(url);
      return bytes === undefined ? undefined : new Response(bytes.slice());
    },
    async put(url, response) {
      if (options.failPut) throw Object.assign(new Error("quota"), { name: "QuotaExceededError" });
      entries.set(url, new Uint8Array(await response.arrayBuffer()));
    },
    async delete(url) {
      return entries.delete(url);
    },
    async keys() {
      return [...entries.keys()].map((url) => ({ url }));
    },
  };
  const storage: CacheStorageLike = {
    async open(name) {
      opened.push(name);
      return cache;
    },
  };
  return { storage, entries, opened };
}
