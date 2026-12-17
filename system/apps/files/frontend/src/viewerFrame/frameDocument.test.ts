// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { directivesOf, reachesTheNetwork } from "../testing/policy";
import { frameDocumentOf, framePolicyOf } from "./frameDocument";

describe("a viewer frame's policy", () => {
  const directives = directivesOf(framePolicyOf("abc123"));

  it("lets nothing reach the network", () => {
    expect(directives.get("default-src")).toEqual(["'none'"]);
    expect(reachesTheNetwork(directives)).toBe(false);
    expect(directives.has("connect-src")).toBe(false);
  });

  it("runs only its own bootstrap and the code it is handed", () => {
    expect(directives.get("script-src")).toEqual(["'nonce-abc123'", "blob:"]);
    expect([...directives.values()].flat()).not.toContain("'unsafe-eval'");
    expect([...directives.values()].flat()).not.toContain("'unsafe-inline'");
  });

  it("keeps forms and the base URL from going anywhere", () => {
    expect(directives.get("form-action")).toEqual(["'none'"]);
    expect(directives.get("base-uri")).toEqual(["'none'"]);
  });

  it("adds what a viewer's own code needs and keeps the rest", () => {
    const added = directivesOf(
      framePolicyOf("abc123", { scriptSources: ["'wasm-unsafe-eval'"], directives: { "img-src": "blob: data:" } }),
    );
    expect(added.get("script-src")).toEqual(["'nonce-abc123'", "blob:", "'wasm-unsafe-eval'"]);
    expect(added.get("img-src")).toEqual(["blob:", "data:"]);
    expect(added.get("default-src")).toEqual(["'none'"]);
    expect(added.get("form-action")).toEqual(["'none'"]);
  });
});

describe("a viewer frame's document", () => {
  const policy = framePolicyOf("abc123");

  it("carries the policy and one script, admitted by its nonce", () => {
    const parsed = new DOMParser().parseFromString(frameDocumentOf("abc123", policy), "text/html");
    const meta = parsed.querySelector('meta[http-equiv="Content-Security-Policy"]');
    expect(meta?.getAttribute("content")).toBe(policy);
    const scripts = parsed.querySelectorAll("script");
    expect(scripts).toHaveLength(1);
    expect(scripts[0].getAttribute("nonce")).toBe("abc123");
    expect(scripts[0].hasAttribute("src")).toBe(false);
  });

  it("puts the policy before the script, so the script runs under it", () => {
    const html = frameDocumentOf("abc123", policy);
    expect(html.indexOf("Content-Security-Policy")).toBeLessThan(html.indexOf("<script"));
  });
});
