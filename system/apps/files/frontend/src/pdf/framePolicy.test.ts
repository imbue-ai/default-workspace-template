import { describe, expect, it } from "vitest";

import { directivesOf, reachesTheNetwork } from "../testing/policy";
import { pdfFramePolicyOf } from "./framePolicy";

describe("the PDF frame's policy", () => {
  const directives = directivesOf(pdfFramePolicyOf("abc123"));

  it("lets nothing reach the network", () => {
    expect(directives.get("default-src")).toEqual(["'none'"]);
    expect(reachesTheNetwork(directives)).toBe(false);
    expect(directives.has("connect-src")).toBe(false);
  });

  it("runs only its own bootstrap, the code it is handed, and WebAssembly", () => {
    expect(directives.get("script-src")).toEqual(["'nonce-abc123'", "blob:", "'wasm-unsafe-eval'"]);
    expect(directives.get("worker-src")).toEqual(["blob:"]);
    expect([...directives.values()].flat()).not.toContain("'unsafe-eval'");
  });

  it("keeps forms and the base URL from going anywhere", () => {
    expect(directives.get("form-action")).toEqual(["'none'"]);
    expect(directives.get("base-uri")).toEqual(["'none'"]);
  });
});
