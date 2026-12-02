// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { frameDocumentOf, framePolicyOf } from "./frameDocument";

/** The policy as directive name to its sources. */
function directivesOf(policy: string): Map<string, string[]> {
  return new Map(
    policy
      .split(";")
      .map((part) => part.trim().split(/\s+/))
      .filter((words) => words[0] !== "")
      .map(([name, ...sources]) => [name, sources]),
  );
}

describe("the PDF frame's policy", () => {
  const directives = directivesOf(framePolicyOf("abc123"));

  it("lets nothing reach the network", () => {
    expect(directives.get("default-src")).toEqual(["'none'"]);
    for (const [name, sources] of directives) {
      for (const source of sources) {
        expect(source, `${name} ${source}`).not.toMatch(/^(https?:|ws|'self'|\*)/);
      }
    }
    expect(directives.has("connect-src")).toBe(false);
  });

  it("runs only its own bootstrap and the code it is handed", () => {
    expect(directives.get("script-src")).toEqual(["'nonce-abc123'", "blob:", "'wasm-unsafe-eval'"]);
    expect(directives.get("worker-src")).toEqual(["blob:"]);
    expect([...directives.values()].flat()).not.toContain("'unsafe-eval'");
  });

  it("keeps forms and the base URL from going anywhere", () => {
    expect(directives.get("form-action")).toEqual(["'none'"]);
    expect(directives.get("base-uri")).toEqual(["'none'"]);
  });
});

describe("the PDF frame's document", () => {
  it("carries the policy and one script, admitted by its nonce", () => {
    const parsed = new DOMParser().parseFromString(frameDocumentOf("abc123"), "text/html");
    const meta = parsed.querySelector('meta[http-equiv="Content-Security-Policy"]');
    expect(meta?.getAttribute("content")).toBe(framePolicyOf("abc123"));
    const scripts = parsed.querySelectorAll("script");
    expect(scripts).toHaveLength(1);
    expect(scripts[0].getAttribute("nonce")).toBe("abc123");
    expect(scripts[0].hasAttribute("src")).toBe(false);
  });

  it("puts the policy before the script, so the script runs under it", () => {
    const html = frameDocumentOf("abc123");
    expect(html.indexOf("Content-Security-Policy")).toBeLessThan(html.indexOf("<script"));
  });
});
