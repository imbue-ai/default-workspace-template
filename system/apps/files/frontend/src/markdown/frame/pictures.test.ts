// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

import { FramePictures } from "./pictures";
import { renderMarkdown } from "./render";

function drawn(text: string) {
  const rendered = renderMarkdown(text);
  const article = document.createElement("article");
  article.append(rendered.fragment);
  return { article, images: rendered.images };
}

function picturesOver() {
  const asked: { id: number; source: string }[] = [];
  let made = 0;
  const revoke = vi.fn();
  const pictures = new FramePictures({
    ask: (id, source) => asked.push({ id, source }),
    urlOf: () => `blob:null/${++made}`,
    revoke,
  });
  return { pictures, asked, revoke };
}

describe("the pictures of a drawn markdown file", () => {
  it("asks the page for each picture's bytes, by the address the file wrote", () => {
    const { pictures, asked } = picturesOver();
    pictures.ask(drawn("![one](a.png) ![two](/home/user/b.svg)").images);
    expect(asked).toEqual([
      { id: 0, source: "a.png" },
      { id: 1, source: "/home/user/b.svg" },
    ]);
  });

  it("draws an answered picture from its bytes", () => {
    const { pictures, asked } = picturesOver();
    const { article, images } = drawn("![one](a.png)");
    pictures.ask(images);
    pictures.show(asked[0].id, new ArrayBuffer(4), "image/png");
    expect(article.querySelector("img")?.getAttribute("src")).toBe("blob:null/1");
  });

  it("puts a refused picture's description in its place, and says why it isn't shown", () => {
    const { pictures, asked } = picturesOver();
    const { article, images } = drawn("![Revenue by quarter](https://example.com/q4.png) ![](missing.png)");
    pictures.ask(images);
    pictures.refuse(asked[0].id, "elsewhere");
    pictures.refuse(asked[1].id, "missing");
    expect(article.querySelector("img")).toBeNull();
    const notes = Array.from(article.querySelectorAll(".markdown-picture-refused"));
    expect(notes.map((note) => note.textContent)).toEqual([
      "Revenue by quarter: pictures from the web aren't shown here.",
      "missing.png: this picture isn't there.",
    ]);
    expect(notes[0].getAttribute("title")).toBe("https://example.com/q4.png");
  });

  it("asks once for a picture shown in several places, and draws it, or says why not, in each", () => {
    const { pictures, asked } = picturesOver();
    const { article, images } = drawn("![a](chart.png) ![b](chart.png) ![c](gone.png) ![d](gone.png)");
    pictures.ask(images);
    expect(asked.map(({ source }) => source)).toEqual(["chart.png", "gone.png"]);
    pictures.show(asked[0].id, new ArrayBuffer(4), "image/png");
    pictures.refuse(asked[1].id, "missing");
    expect(Array.from(article.querySelectorAll("img"), (image) => image.getAttribute("src"))).toEqual([
      "blob:null/1",
      "blob:null/1",
    ]);
    expect(Array.from(article.querySelectorAll(".markdown-picture-refused"), (note) => note.textContent)).toEqual([
      "c: this picture isn't there.",
      "d: this picture isn't there.",
    ]);
  });

  it("lets go of the pictures of the document drawn before, and takes no late answer for them", () => {
    const { pictures, asked, revoke } = picturesOver();
    const first = drawn("![one](a.png) ![two](b.png)");
    pictures.ask(first.images);
    pictures.show(asked[0].id, new ArrayBuffer(4), "image/png");
    pictures.ask(drawn("![three](c.png)").images);
    expect(revoke).toHaveBeenCalledWith("blob:null/1");
    pictures.show(asked[1].id, new ArrayBuffer(4), "image/png");
    expect(first.article.querySelectorAll("img")[1].hasAttribute("src")).toBe(false);
  });
});
