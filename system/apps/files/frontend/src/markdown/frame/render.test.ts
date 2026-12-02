// @vitest-environment jsdom
import { describe, expect, it } from "vitest";

import { renderMarkdown } from "./render";

function shown(text: string): HTMLElement {
  const article = document.createElement("article");
  article.append(renderMarkdown(text).fragment);
  return article;
}

describe("a markdown file's text, drawn", () => {
  it("draws GitHub-flavoured markdown: headings, emphasis, lists, tables, task lists, struck text and code", () => {
    const article = shown(
      [
        "# Plan",
        "",
        "Some **bold** and *slanted* and ~~struck~~ words, with `code`.",
        "",
        "1. first",
        "2. second",
        "",
        "- [x] done",
        "- [ ] to do",
        "",
        "| Name | Count |",
        "|:-----|------:|",
        "| a    |     1 |",
        "",
        "```python",
        "print('hi')",
        "```",
      ].join("\n"),
    );
    expect(article.querySelector("h1")?.textContent).toBe("Plan");
    expect(article.querySelector("strong")?.textContent).toBe("bold");
    expect(article.querySelector("em")?.textContent).toBe("slanted");
    expect(article.querySelector("del")?.textContent).toBe("struck");
    expect(article.querySelector("p code")?.textContent).toBe("code");
    expect(Array.from(article.querySelectorAll("ol > li"), (item) => item.textContent)).toEqual(["first", "second"]);
    expect(article.querySelector("th:last-child")?.getAttribute("align")).toBe("right");
    expect(article.querySelector("td")?.textContent).toBe("a");
    expect(article.querySelector("pre > code.language-python")?.textContent).toBe("print('hi')\n");
  });

  it("draws a task list's boxes ticked as written, and none of them can be ticked", () => {
    const article = shown("- [x] done\n- [ ] to do\n");
    const boxes = Array.from(article.querySelectorAll<HTMLInputElement>("li.task-list-item > input"));
    expect(boxes.map((box) => [box.type, box.checked, box.disabled])).toEqual([
      ["checkbox", true, true],
      ["checkbox", false, true],
    ]);
    expect(article.querySelector("ul")?.classList.contains("contains-task-list")).toBe(true);
  });

  it("keeps a single line break inside its paragraph, as GitHub does", () => {
    const article = shown("line one\nline two");
    expect(article.querySelectorAll("p")).toHaveLength(1);
    expect(article.querySelector("br")).toBeNull();
  });

  it("gives each heading an id a link to it can find, each id once", () => {
    const article = shown("# Setup\n\n## Setup\n\n### Hello, World!\n\n#### Ünïcode héading");
    expect(Array.from(article.querySelectorAll("h1, h2, h3, h4"), (heading) => heading.id)).toEqual([
      "user-content-setup",
      "user-content-setup-1",
      "user-content-hello-world",
      "user-content-ünïcode-héading",
    ]);
  });

  it("keeps no script, handler, frame, form or style a file carries", () => {
    const article = shown(
      [
        "<script>window.ran = true</script>",
        '<img src="x.png" onerror="window.ran = true">',
        '<iframe src="https://example.com"></iframe>',
        '<form action="https://example.com"><button>Send</button><textarea>x</textarea></form>',
        "<style>body { display: none }</style>",
        '<p style="color: red" onclick="window.ran = true">styled</p>',
        "",
        "[run](javascript:alert(1))",
      ].join("\n"),
    );
    expect(article.querySelector("script, iframe, form, button, textarea, style")).toBeNull();
    expect(article.querySelector("[onerror], [onclick], [style]")).toBeNull();
    expect(article.querySelector("a")?.hasAttribute("href")).toBe(false);
    expect(article.textContent).toContain("styled");
  });

  it("keeps an address on the file's HTML links alone: an SVG or MathML link, or an image map, has none", () => {
    const article = shown(
      [
        '<svg><a href="https://example.com/a"><text>svg</text></a></svg>',
        "",
        '<svg xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="https://example.com/b"><text>xlink</text></a></svg>',
        "",
        '<math><mi href="https://example.com/c">x</mi></math>',
        "",
        '<img src="map.png" usemap="#m" alt="mapped"><map name="m"><area href="https://example.com/d" alt="area"></map>',
        "",
        "[kept](https://example.com/e)",
      ].join("\n"),
    );
    const addressed = Array.from(article.querySelectorAll("*")).filter((element) =>
      Array.from(element.attributes).some((attribute) => attribute.localName === "href"),
    );
    expect(addressed.map((element) => element.outerHTML)).toEqual(['<a href="https://example.com/e">kept</a>']);
    expect(article.querySelector("area, map")).toBeNull();
    expect(article.textContent).toContain("svg");
    expect(article.querySelector('img[alt="mapped"]')).not.toBeNull();
  });

  it("keeps a file's own ids and names from standing in for the frame's own names", () => {
    const article = shown('<a name="addEventListener"></a>\n<div id="parent">x</div>\n<h2 id="install">Install</h2>');
    expect(article.querySelector("a")?.getAttribute("name")).toBe("user-content-addEventListener");
    expect(article.querySelector("div")?.id).toBe("user-content-parent");
    expect(article.querySelector("h2")?.id).toBe("user-content-install");
  });

  it("takes each picture's source off for the page to read, and leaves a picture written into the file as it is", () => {
    const inline = "data:image/png;base64,iVBORw0KGgo=";
    const rendered = renderMarkdown(
      `![chart](charts/q4.png "Q4")\n\n<img src="/home/user/workspace/logo.svg" width="40">\n\n![dot](${inline})`,
    );
    expect(rendered.images.map(({ source }) => source)).toEqual(["charts/q4.png", "/home/user/workspace/logo.svg"]);
    for (const { element } of rendered.images) expect(element.hasAttribute("src")).toBe(false);
    expect(rendered.images[0].element.alt).toBe("chart");
    expect(rendered.images[1].element.getAttribute("width")).toBe("40");
    const article = document.createElement("article");
    article.append(rendered.fragment);
    expect(article.querySelector('img[alt="dot"]')?.getAttribute("src")).toBe(inline);
  });

  it("keeps each link's address as the file wrote it, for the page to follow", () => {
    const article = shown(
      "[next](other.md) [abs](/home/user/x.md) [file](file:///home/user/a.md) [slack](slack://open) [top](#plan)",
    );
    expect(Array.from(article.querySelectorAll("a"), (link) => link.getAttribute("href"))).toEqual([
      "other.md",
      "/home/user/x.md",
      "file:///home/user/a.md",
      "slack://open",
      "#plan",
    ]);
  });

  it("shows a file's front matter as it is written, above the document", () => {
    const article = shown("---\nname: plan\ndescription: what we do\n---\n# Title\n");
    const frontMatter = article.querySelector("pre.markdown-front-matter > code");
    expect(frontMatter?.textContent).toBe("name: plan\ndescription: what we do");
    expect(article.querySelector("h1")?.textContent).toBe("Title");
    expect(article.querySelector("h2")).toBeNull();
  });
});
