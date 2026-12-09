import { describe, expect, it } from "vitest";
import type { TemplateCatalog } from "../models/TemplateCatalog";
import { listingKey } from "../models/TemplateCatalog";
import { catalogAppRecord, catalogTemplateRecord } from "../testing/records";
import { FEATURED_COUNT, listingCaption, showcaseSections } from "./TemplateShowcase";

function catalog(overrides: Partial<TemplateCatalog>): TemplateCatalog {
  return {
    generated_at: "",
    templates: ["a", "b", "c", "d", "e"].map((slug) => catalogTemplateRecord(slug)),
    apps: [],
    shelves: [],
    ...overrides,
  };
}

function keys(sections: ReturnType<typeof showcaseSections>): { featured: string[]; more: string[] } {
  return { featured: sections.featured.map(listingKey), more: sections.more.map(listingKey) };
}

describe("showcaseSections", () => {
  it("features the first shelf in its own order and puts every other listing under More, each once", () => {
    const sections = showcaseSections(
      catalog({
        shelves: [
          { key: "popular", title: "Most popular", slugs: ["d", "b", "d", "a", "c"] },
          { key: "later", title: "Later", slugs: ["e"] },
        ],
      }),
    );
    expect(keys(sections)).toEqual({ featured: ["d", "b", "a"], more: ["c", "e"] });
    expect(sections.featured).toHaveLength(FEATURED_COUNT);
  });

  it("skips a shelf that names nothing the catalog carries", () => {
    const sections = showcaseSections(
      catalog({
        shelves: [
          { key: "gone", title: "Gone", slugs: ["missing", "app:missing"] },
          { key: "real", title: "Real", slugs: ["e"] },
        ],
      }),
    );
    expect(keys(sections)).toEqual({ featured: ["e"], more: ["a", "b", "c", "d"] });
  });

  it("with no usable shelf, features the first listings, apps before templates", () => {
    const sections = showcaseSections(catalog({ apps: [catalogAppRecord("weather")] }));
    expect(keys(sections)).toEqual({ featured: ["app:weather", "a", "b"], more: ["c", "d", "e"] });
  });

  it("an empty catalog has nothing in either section", () => {
    expect(keys(showcaseSections(catalog({ templates: [] })))).toEqual({ featured: [], more: [] });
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
