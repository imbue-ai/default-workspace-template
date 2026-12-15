// @vitest-environment jsdom
import "@imbue/workspace-ui/src/testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it } from "vitest";
import { ShowcasePicture } from "./ShowcaseMedia";

afterEach(() => {
  unmountViews();
});

describe("a Showcase picture", () => {
  it("shows the file, and the placeholder once the bucket says it has no such file", () => {
    const root = mountView(() =>
      m(ShowcasePicture, {
        src: "https://example.test/demo.gif",
        alt: "Relay in use",
        aspect: "landscape",
        placeholderLabel: "Demo coming soon",
        frameClass: "",
      }),
    );
    const image = root.querySelector<HTMLImageElement>("img")!;
    expect(image.getAttribute("src")).toBe("https://example.test/demo.gif");
    expect(image.getAttribute("alt")).toBe("Relay in use");
    expect(root.querySelector("[data-media-missing]")).toBeNull();

    image.dispatchEvent(new Event("error"));
    m.redraw.sync();
    expect(root.querySelector("img")).toBeNull();
    expect(root.querySelector("[data-media-missing]")!.textContent).toBe("Demo coming soon");
  });

  it("frames a reel in portrait and a demo in landscape", () => {
    const root = mountView(() =>
      m("div", [
        m(ShowcasePicture, { src: "", alt: "", aspect: "portrait", placeholderLabel: "Reel", frameClass: "" }),
        m(ShowcasePicture, { src: "", alt: "", aspect: "landscape", placeholderLabel: "Demo", frameClass: "" }),
      ]),
    );
    const frames = root.querySelectorAll(".getting-started-media");
    expect(frames[0].className).toContain("aspect-9/16");
    expect(frames[1].className).toContain("aspect-video");
    // With no file at all, each is its placeholder.
    expect(Array.from(frames).map((frame) => frame.textContent)).toEqual(["Reel", "Demo"]);
  });
});
