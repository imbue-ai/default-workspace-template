import { describe, expect, it } from "vitest";
import type { TemplateCatalog } from "../models/TemplateCatalog";
import { listingKey } from "../models/TemplateCatalog";
import { catalogAppRecord, catalogTemplateRecord } from "../testing/records";
import { listingCaption, listingCategory, showcaseOrder } from "./TemplateShowcase";

function catalog(overrides: Partial<TemplateCatalog>): TemplateCatalog {
  return {
    generated_at: "",
    templates: ["a", "b", "c", "d", "e"].map((slug) => catalogTemplateRecord(slug)),
    apps: [],
    shelves: [],
    ...overrides,
  };
}

function keys(order: ReturnType<typeof showcaseOrder>): string[] {
  return order.listings.map(listingKey);
}

describe("showcaseOrder", () => {
  it("leads with the first shelf in its own order, then every other listing, each once", () => {
    const order = showcaseOrder(
      catalog({
        shelves: [
          { key: "popular", title: "Most popular", slugs: ["d", "b", "d", "a"] },
          { key: "later", title: "Later", slugs: ["e"] },
        ],
      }),
    );
    expect(keys(order)).toEqual(["d", "b", "a", "c", "e"]);
    expect(order.leadShelfKey).toBe("popular");
  });

  it("skips a shelf that names nothing the catalog carries", () => {
    const order = showcaseOrder(
      catalog({
        shelves: [
          { key: "gone", title: "Gone", slugs: ["missing", "app:missing"] },
          { key: "real", title: "Real", slugs: ["e"] },
        ],
      }),
    );
    expect(keys(order)).toEqual(["e", "a", "b", "c", "d"]);
    expect(order.leadShelfKey).toBe("real");
  });

  it("with no usable shelf, lists everything, apps before templates", () => {
    const order = showcaseOrder(catalog({ apps: [catalogAppRecord("weather")] }));
    expect(keys(order)).toEqual(["app:weather", "a", "b", "c", "d", "e"]);
    expect(order.leadShelfKey).toBeNull();
  });

  it("an empty catalog has nothing to show", () => {
    expect(keys(showcaseOrder(catalog({ templates: [] })))).toEqual([]);
  });
});

describe("listingCaption", () => {
  it("reads the title, author and description off a template or an app", () => {
    expect(listingCaption({ kind: "template", template: catalogTemplateRecord("inbox") })).toEqual({
      title: "Inbox",
      author: "someone",
      description: "What inbox does.",
    });
    expect(listingCaption({ kind: "app", app: catalogAppRecord("weather", { author: "sky" }) })).toEqual({
      title: "Weather",
      author: "sky",
      description: "What weather does.",
    });
  });
});

describe("listingCategory", () => {
  const shelved = catalog({
    apps: [catalogAppRecord("weather")],
    shelves: [
      { key: "popular", title: "Most popular", slugs: ["a", "b", "app:weather"] },
      { key: "inbox", title: "Rethink your inbox", slugs: ["a"] },
      { key: "fun", title: "Just for the fun of it", slugs: ["a", "app:weather"] },
    ],
  });

  it("is the first shelf naming the listing, passing over the one Featured came from", () => {
    expect(listingCategory(shelved, { kind: "template", template: catalogTemplateRecord("a") }, "popular")).toBe(
      "Rethink your inbox",
    );
    expect(listingCategory(shelved, { kind: "app", app: catalogAppRecord("weather") }, "popular")).toBe(
      "Just for the fun of it",
    );
  });

  it("is empty when only the skipped shelf names it, and takes any shelf when none is skipped", () => {
    expect(listingCategory(shelved, { kind: "template", template: catalogTemplateRecord("b") }, "popular")).toBe("");
    expect(listingCategory(shelved, { kind: "template", template: catalogTemplateRecord("b") }, null)).toBe(
      "Most popular",
    );
  });
});
