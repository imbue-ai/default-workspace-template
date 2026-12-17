// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ThemeIcons } from "../model/themes";
import { themeRecord } from "../testing/records";
import { appGlyph } from "./glyphs";
import { resetThemeIconsForTests, setIconTheme, themedIconFor, transformPixels } from "./themeIcons";

afterEach(() => {
  resetThemeIconsForTests();
  vi.restoreAllMocks();
});

const STANDARD_MARKUP = '<svg viewBox="0 0 216 216"><rect width="216" height="216" fill="#2f6b4f"/></svg>';

function icons(overrides: Partial<ThemeIcons>): ThemeIcons {
  return {
    format: "png",
    size: 32,
    rendering: "pixelated",
    background: "transparent",
    palette: [],
    max_colors: null,
    derive: "none",
    fallback_url: "/api/themes/paper/icons/app.png",
    apps: { files: "/api/themes/paper/icons/files.png" },
    ...overrides,
  };
}

describe("themedIconFor", () => {
  it("draws the standard icon under the standard theme", () => {
    setIconTheme(themeRecord("standard"));
    expect(themedIconFor("files", () => STANDARD_MARKUP)).toBeNull();
  });

  it("draws the theme's own icon for an app it has one for, and its generic program icon otherwise", () => {
    setIconTheme(themeRecord("paper", { icons: icons({}) }));

    expect(themedIconFor("files", () => STANDARD_MARKUP)).toEqual({
      url: "/api/themes/paper/icons/files.png",
      source: "theme",
      isPixelated: true,
    });
    expect(themedIconFor("notes", () => STANDARD_MARKUP)).toEqual({
      url: "/api/themes/paper/icons/app.png",
      source: "fallback",
      isPixelated: true,
    });
  });

  it("never takes a property every object has for an app's icon", () => {
    setIconTheme(themeRecord("paper", { icons: icons({}) }));

    expect(themedIconFor("constructor", () => STANDARD_MARKUP)?.source).toBe("fallback");
    expect(themedIconFor("toString", () => STANDARD_MARKUP)?.source).toBe("fallback");
  });

  it("shows the fallback while an icon is derived from the standard one, which needs a canvas", () => {
    setIconTheme(themeRecord("paper", { icons: icons({ derive: "monochrome" }) }));

    // jsdom has no canvas, so the derivation never lands and the fallback keeps showing.
    expect(themedIconFor("notes", () => STANDARD_MARKUP)?.source).toBe("fallback");
    expect(themedIconFor("notes", () => STANDARD_MARKUP)?.source).toBe("fallback");
  });

  it("derives again when the app registers a new standard icon, and only then", () => {
    setIconTheme(themeRecord("paper", { icons: icons({ derive: "monochrome" }) }));
    const createElement = vi.spyOn(document, "createElement");
    const derivationsStarted = (): number =>
      createElement.mock.calls.filter(([tagName]) => tagName === "canvas").length;

    themedIconFor("notes", () => STANDARD_MARKUP);
    themedIconFor("notes", () => STANDARD_MARKUP);
    expect(derivationsStarted()).toBe(1);

    themedIconFor("notes", () => STANDARD_MARKUP.replace("#2f6b4f", "#7a3b2e"));
    expect(derivationsStarted()).toBe(2);
  });

  it("derives an app's icon once, whatever size each surface draws it at", () => {
    setIconTheme(themeRecord("paper", { icons: icons({ derive: "monochrome" }) }));
    const createElement = vi.spyOn(document, "createElement");
    const derivationsStarted = (): number =>
      createElement.mock.calls.filter(([tagName]) => tagName === "canvas").length;

    appGlyph({ name: "notes", icon: STANDARD_MARKUP }, 20);
    appGlyph({ name: "notes", icon: STANDARD_MARKUP }, 48);
    expect(derivationsStarted()).toBe(1);
  });

  it("forgets the icons derived under a theme once another is drawn", () => {
    const paper = themeRecord("paper", { icons: icons({ derive: "monochrome" }) });
    const ink = themeRecord("ink", { icons: icons({ derive: "monochrome" }) });
    const createElement = vi.spyOn(document, "createElement");
    const derivationsStarted = (): number =>
      createElement.mock.calls.filter(([tagName]) => tagName === "canvas").length;

    setIconTheme(paper);
    themedIconFor("notes", () => STANDARD_MARKUP);
    setIconTheme(paper);
    themedIconFor("notes", () => STANDARD_MARKUP);
    expect(derivationsStarted()).toBe(1);

    setIconTheme(ink);
    themedIconFor("notes", () => STANDARD_MARKUP);
    setIconTheme(paper);
    themedIconFor("notes", () => STANDARD_MARKUP);
    expect(derivationsStarted()).toBe(3);
  });

  it("marks the glyph the desktop draws with the part and where its icon came from", () => {
    setIconTheme(themeRecord("paper", { icons: icons({}) }));
    const themed = appGlyph({ name: "files", icon: "" }, 20);
    expect(themed).toContain('data-part="app-icon"');
    expect(themed).toContain('data-icon-source="theme"');
    expect(themed).toContain("image-rendering: pixelated");

    setIconTheme(themeRecord("standard"));
    expect(appGlyph({ name: "files", icon: "" }, 20)).toContain('data-icon-source="standard"');
  });

  it("keeps an icon's URL inside its attribute", () => {
    setIconTheme(themeRecord("paper", { icons: icons({ apps: { files: '/icon.png?a=1&b="x"><script>' } }) }));
    const host = document.createElement("div");
    host.innerHTML = appGlyph({ name: "files", icon: "" }, 20);

    expect(host.querySelector("script")).toBeNull();
    expect(host.querySelector("image")?.getAttribute("href")).toBe('/icon.png?a=1&b="x"><script>');
  });
});

describe("an icon the shell serves that fails to load", () => {
  const FILES_URL = "/api/themes/paper/icons/files.png";

  class FakeImage {
    static made: FakeImage[] = [];
    static isDecodable = true;
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    src = "";
    constructor() {
      FakeImage.made.push(this);
    }
    decode(): Promise<void> {
      return FakeImage.isDecodable ? Promise.resolve() : Promise.reject(new Error("not an image"));
    }
  }

  type Answer = number | "unanswered";
  let answers: Answer[] = [];
  const fetchedUrls: string[] = [];
  let objectUrlCount = 0;
  const revokedUrls: string[] = [];

  function answerFetches(...queued: Answer[]): void {
    answers = queued;
  }

  function useFakes(): void {
    FakeImage.made = [];
    FakeImage.isDecodable = true;
    answers = [];
    fetchedUrls.length = 0;
    revokedUrls.length = 0;
    objectUrlCount = 0;
    vi.useFakeTimers();
    vi.stubGlobal("Image", FakeImage);
    vi.stubGlobal("fetch", (url: string) => {
      fetchedUrls.push(url);
      const answer = answers.shift() ?? "unanswered";
      if (answer === "unanswered") return Promise.reject(new TypeError("Failed to fetch"));
      return Promise.resolve({ status: answer, ok: answer < 300, blob: () => Promise.resolve(new Blob(["icon"])) });
    });
    URL.createObjectURL = () => `blob:icon-${++objectUrlCount}`;
    URL.revokeObjectURL = (url: string) => void revokedUrls.push(url);
  }

  function failFirstLoad(url: string): void {
    const image = FakeImage.made.find((made) => made.src === url);
    image?.onerror?.();
  }

  const settle = (): Promise<void> => vi.advanceTimersByTimeAsync(0).then(() => undefined);
  const drawnFiles = (): string | undefined => themedIconFor("files", () => STANDARD_MARKUP)?.url;

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("shows the app's standard icon while it is fetched again, then the fetched icon", async () => {
    useFakes();
    setIconTheme(themeRecord("paper", { icons: icons({}) }));
    answerFetches(200);

    expect(drawnFiles()).toBe(FILES_URL);
    failFirstLoad(FILES_URL);
    expect(drawnFiles()).toBeUndefined();
    expect(appGlyph({ name: "files", icon: STANDARD_MARKUP }, 20)).toContain('data-icon-source="standard"');

    await settle();
    expect(fetchedUrls).toEqual([FILES_URL]);
    expect(drawnFiles()).toBe("blob:icon-1");
  });

  it("retries a fetch the shell did not answer a few times, then again with the next catalog", async () => {
    useFakes();
    const paper = themeRecord("paper", { icons: icons({}) });
    setIconTheme(paper);
    answerFetches("unanswered", 503, 502, "unanswered", 200);

    drawnFiles();
    failFirstLoad(FILES_URL);
    await settle();
    await vi.advanceTimersByTimeAsync(1_000);
    await vi.advanceTimersByTimeAsync(5_000);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchedUrls.length).toBe(4);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(fetchedUrls.length).toBe(4);
    expect(drawnFiles()).toBeUndefined();

    setIconTheme(paper);
    await settle();
    expect(fetchedUrls.length).toBe(5);
    expect(drawnFiles()).toBe("blob:icon-1");
  });

  it("never asks again for an icon the shell refuses or that cannot be decoded", async () => {
    useFakes();
    const paper = themeRecord("paper", { icons: icons({}) });
    setIconTheme(paper);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    answerFetches(404, 200);

    drawnFiles();
    themedIconFor("notes", () => STANDARD_MARKUP);
    failFirstLoad(FILES_URL);
    await settle();
    FakeImage.isDecodable = false;
    failFirstLoad("/api/themes/paper/icons/app.png");
    await settle();
    expect(fetchedUrls.length).toBe(2);

    setIconTheme(paper);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(fetchedUrls.length).toBe(2);
    expect(drawnFiles()).toBeUndefined();
    expect(themedIconFor("notes", () => STANDARD_MARKUP)).toBeNull();
    expect(revokedUrls).toEqual(["blob:icon-1"]);
  });

  it("lets go of a fetched icon once its theme's revision changes", async () => {
    useFakes();
    setIconTheme(themeRecord("paper", { icons: icons({}) }));
    answerFetches(200);
    drawnFiles();
    failFirstLoad(FILES_URL);
    await settle();
    expect(drawnFiles()).toBe("blob:icon-1");

    setIconTheme(themeRecord("paper", { icons: icons({ apps: { files: `${FILES_URL}?v=2` } }) }));
    expect(revokedUrls).toEqual(["blob:icon-1"]);
    expect(drawnFiles()).toBe(`${FILES_URL}?v=2`);
  });

  it("loads each served icon once, however often it is drawn", () => {
    useFakes();
    setIconTheme(themeRecord("paper", { icons: icons({}) }));
    appGlyph({ name: "files", icon: "" }, 20);
    appGlyph({ name: "files", icon: "" }, 48);
    expect(FakeImage.made.length).toBe(1);
  });
});

describe("transformPixels", () => {
  function pixels(...rgba: number[][]): Uint8ClampedArray {
    return new Uint8ClampedArray(rgba.flat());
  }

  it("turns every opaque pixel black or white by brightness for a monochrome theme, and alpha to all or none", () => {
    const data = pixels([30, 40, 50, 255], [220, 210, 200, 200], [100, 100, 100, 60]);
    transformPixels(data, icons({ derive: "monochrome" }));
    expect(Array.from(data)).toEqual([0, 0, 0, 255, 255, 255, 255, 255, 100, 100, 100, 0]);
  });

  it("makes alpha all or none for a pixelate derivation under a smooth theme, and leaves the colors", () => {
    const data = pixels([30, 40, 50, 200], [220, 210, 200, 60]);
    transformPixels(data, icons({ derive: "pixelate", rendering: "smooth" }));
    expect(Array.from(data)).toEqual([30, 40, 50, 255, 220, 210, 200, 0]);
  });

  it("maps to the palette, or to evenly spaced levels when there is none", () => {
    const toPalette = pixels([250, 10, 10, 255]);
    transformPixels(toPalette, icons({ derive: "quantize", palette: ["#000000", "#ff0000", "#ffffff"] }));
    expect(Array.from(toPalette)).toEqual([255, 0, 0, 255]);

    const toLevels = pixels([120, 10, 250, 255]);
    transformPixels(toLevels, icons({ derive: "quantize", max_colors: 8, rendering: "smooth" }));
    expect(Array.from(toLevels)).toEqual([0, 0, 255, 255]);
  });
});
