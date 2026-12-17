import { describe, expect, it } from "vitest";

import { directivesOf, reachesTheNetwork } from "../testing/policy";
import { markdownFramePolicyOf } from "./framePolicy";

describe("the markdown frame's policy", () => {
  const directives = directivesOf(markdownFramePolicyOf("abc123"));

  it("lets nothing reach the network", () => {
    expect(directives.get("default-src")).toEqual(["'none'"]);
    expect(reachesTheNetwork(directives)).toBe(false);
    expect(directives.has("connect-src")).toBe(false);
  });

  it("runs only its own bootstrap and the code it is handed, with no workers and no WebAssembly", () => {
    expect(directives.get("script-src")).toEqual(["'nonce-abc123'", "blob:"]);
    expect(directives.has("worker-src")).toBe(false);
  });

  it("draws only the pictures the frame itself holds", () => {
    expect(directives.get("img-src")).toEqual(["blob:", "data:"]);
    expect(directives.has("media-src")).toBe(false);
    expect(directives.has("font-src")).toBe(false);
  });

  it("keeps forms and the base URL from going anywhere", () => {
    expect(directives.get("form-action")).toEqual(["'none'"]);
    expect(directives.get("base-uri")).toEqual(["'none'"]);
  });
});
