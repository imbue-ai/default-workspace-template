// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import m from "mithril";
import { Avatar, monogramOf, type AvatarAttrs } from "./Avatar";

function render(root: HTMLElement, attrs: AvatarAttrs): HTMLElement {
  m.render(root, m(Avatar, attrs));
  const element = root.querySelector<HTMLElement>(".avatar");
  if (element === null) throw new Error("Avatar did not render");
  return element;
}

describe("monogramOf", () => {
  it("takes the first letters of the first and last words", () => {
    expect(monogramOf("ada king lovelace")).toBe("AL");
    expect(monogramOf("  Grace ")).toBe("G");
  });

  it("falls back to the email, then to a question mark", () => {
    expect(monogramOf("", "pat@example.com")).toBe("P");
    expect(monogramOf(" ", null)).toBe("?");
    expect(monogramOf("")).toBe("?");
  });
});

describe("Avatar", () => {
  it("draws a monogram on the person's colour at the given size", () => {
    const avatar = render(document.createElement("div"), { name: "Ada Lovelace", color: "#123456", size: 32 });
    expect(avatar.textContent).toBe("AL");
    expect(avatar.style.width).toBe("32px");
    expect(avatar.style.getPropertyValue("--fill-color")).toBe("#123456");
    expect(avatar.classList.contains("bg-fill")).toBe(true);
    expect(avatar.classList.contains("rounded-full")).toBe(true);
    expect(avatar.classList.contains("type-caption")).toBe(true);
    expect(avatar.getAttribute("data-part")).toBe("person-avatar");
    expect(avatar.getAttribute("data-avatar")).toBe("monogram");
  });

  it("uses the neutral fill with no colour, and micro text below 24px", () => {
    const avatar = render(document.createElement("div"), { name: "Ada", size: 20 });
    expect(avatar.classList.contains("bg-surface-neutral")).toBe(true);
    expect(avatar.classList.contains("type-micro")).toBe(true);
    expect(avatar.style.getPropertyValue("--fill-color")).toBe("");
  });

  it("shows the picture, and the monogram once its URL fails, until a new URL is given", () => {
    const root = document.createElement("div");
    let avatar = render(root, { name: "Ada", pictureUrl: "/a.png", color: "#123456", size: 24 });
    const image = avatar.querySelector("img");
    expect(image?.getAttribute("src")).toBe("/a.png");
    expect(image?.getAttribute("alt")).toBe("A");
    expect(avatar.classList.contains("bg-fill")).toBe(false);
    image?.dispatchEvent(new Event("error"));
    avatar = render(root, { name: "Ada", pictureUrl: "/a.png", color: "#123456", size: 24 });
    expect(avatar.querySelector("img")).toBeNull();
    expect(avatar.textContent).toBe("A");
    expect(avatar.classList.contains("bg-fill")).toBe(true);
    avatar = render(root, { name: "Ada", pictureUrl: "/b.png", color: "#123456", size: 24 });
    expect(avatar.querySelector("img")?.getAttribute("src")).toBe("/b.png");
  });

  it("draws an invited person as a dashed circle with an envelope", () => {
    const avatar = render(document.createElement("div"), {
      name: "",
      email: "pat@example.com",
      pictureUrl: "/a.png",
      size: 32,
      variant: "invited",
      shape: "squircle",
    });
    expect(avatar.classList.contains("border-dashed")).toBe(true);
    expect(avatar.classList.contains("rounded-full")).toBe(true);
    expect(avatar.querySelector("svg")).not.toBeNull();
    expect(avatar.querySelector("img")).toBeNull();
    expect(avatar.getAttribute("data-avatar")).toBe("invited");
  });

  it("draws a squircle, and a glyph in place of the monogram", () => {
    const squircle = render(document.createElement("div"), { name: "Build Agent", size: 32, shape: "squircle" });
    expect(squircle.classList.contains("rounded-squircle")).toBe(true);
    expect(squircle.textContent).toBe("BA");
    const silhouette = render(document.createElement("div"), { name: "", size: 32, glyph: "user", color: "#123456" });
    expect(silhouette.querySelector("svg")).not.toBeNull();
    expect(silhouette.classList.contains("bg-surface-neutral")).toBe(true);
  });

  it("carries a name tooltip only when asked, plus the caller's attributes and classes", () => {
    const plain = render(document.createElement("div"), { name: "Ada", size: 24 });
    expect(plain.hasAttribute("data-hover-tooltip")).toBe(false);
    expect(plain.hasAttribute("title")).toBe(false);
    const tipped = render(document.createElement("div"), {
      name: "Ada",
      size: 24,
      tooltip: true,
      extra: "opacity-disabled",
      "data-person": "ada",
    });
    expect(tipped.getAttribute("data-hover-tooltip")).toBe("Ada");
    expect(tipped.getAttribute("data-person")).toBe("ada");
    expect(tipped.classList.contains("opacity-disabled")).toBe(true);
  });
});
