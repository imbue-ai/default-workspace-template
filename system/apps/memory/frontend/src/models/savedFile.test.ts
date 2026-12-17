// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { renderSavedFile } from "./savedFile";

function bodyOf(html: string): HTMLElement {
  const holder = document.createElement("div");
  holder.innerHTML = html;
  return holder;
}

describe("renderSavedFile", () => {
  it("renders the body's markdown as elements", () => {
    const { bodyHtml } = renderSavedFile("Lead with the answer.\n\n**Why:** it helps.\n\n- one\n- two\n");
    const body = bodyOf(bodyHtml);
    expect(body.querySelector("strong")?.textContent).toBe("Why:");
    expect([...body.querySelectorAll("li")].map((item) => item.textContent)).toEqual(["one", "two"]);
  });

  it("keeps the front matter's fields apart, as written, and out of the body", () => {
    const { frontMatter, bodyHtml } = renderSavedFile(
      "---\nname: tea\ndescription: Likes green tea\nmetadata:\n  type: user\n---\n\nThe user likes green tea.\n",
    );
    expect(frontMatter).toBe("name: tea\ndescription: Likes green tea\nmetadata:\n  type: user");
    expect(bodyOf(bodyHtml).textContent?.trim()).toBe("The user likes green tea.");
  });

  it("ends the front matter at its first closing fence, so a rule in the body stays in the body", () => {
    const { frontMatter, bodyHtml } = renderSavedFile("---\nname: tea\n---\n\nAbove the rule.\n\n---\n\nBelow it.\n");
    expect(frontMatter).toBe("name: tea");
    const body = bodyOf(bodyHtml);
    expect(body.querySelector("hr")).not.toBeNull();
    expect(body.textContent).toContain("Above the rule.");
  });

  it("has no front matter for a file without one", () => {
    expect(renderSavedFile("- [Tea](tea.md) — likes tea").frontMatter).toBeNull();
  });

  it("runs nothing the file says: scripts, handlers and javascript: links are taken out", () => {
    const { bodyHtml } = renderSavedFile(
      '<script>alert(1)</script>\n\n<img src=x onerror="alert(2)">\n\n[go](javascript:alert(3))\n\n<b onclick="alert(4)">bold</b>\n',
    );
    const body = bodyOf(bodyHtml);
    expect(body.querySelector("script")).toBeNull();
    expect(bodyHtml).not.toContain("alert");
    expect(body.querySelector("b")?.textContent).toBe("bold");
  });

  it("drops a style block and style attributes, which would restyle the page", () => {
    const { bodyHtml } = renderSavedFile(
      // After a paragraph, as in a real note: a <style> that opens a document is moved to its head by the parser.
      'Some words.\n\n<style>body { display: none }</style>\n\n<p style="color: red">Plain words.</p>\n',
    );
    const body = bodyOf(bodyHtml);
    expect(body.querySelector("style")).toBeNull();
    expect(body.querySelector("[style]")).toBeNull();
    expect(body.textContent).toContain("Plain words.");
  });

  it("drops players and frames, which would load from elsewhere", () => {
    const { bodyHtml } = renderSavedFile(
      '<video src="https://example.com/v.mp4"></video>\n\n<audio src="https://example.com/a.mp3"></audio>\n\n' +
        '<iframe src="https://example.com/"></iframe>\n',
    );
    expect(bodyOf(bodyHtml).querySelector("video, audio, source, track, iframe")).toBeNull();
    expect(bodyHtml).not.toContain("example.com");
  });

  it("drops SVG, with its pictures and links", () => {
    const { bodyHtml } = renderSavedFile(
      '<svg><image href="https://example.com/p.png"/><a href="https://example.com/x"><text>go</text></a></svg>\n',
    );
    const body = bodyOf(bodyHtml);
    expect(body.querySelector("svg, image")).toBeNull();
    expect(bodyHtml).not.toContain("example.com");
  });

  it("drops MathML, with its links", () => {
    const { bodyHtml } = renderSavedFile('<math><mi href="https://example.com/x">x</mi></math>\n');
    expect(bodyOf(bodyHtml).querySelector("math")).toBeNull();
    expect(bodyHtml).not.toContain("example.com");
  });
});
