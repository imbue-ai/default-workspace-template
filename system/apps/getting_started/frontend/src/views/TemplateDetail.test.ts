import { describe, expect, it } from "vitest";

import { catalogAppRecord, catalogTemplateRecord } from "../testing/records";
import {
  adoptTemplateUrlMessage,
  createWorkspaceFromTemplateUrlMessage,
  requirementsForRepository,
  templateRequirements,
} from "./TemplateDetail";

describe("templateRequirements", () => {
  it("lists accounts by scope with their permissions joined, then the model, keys, and packages", () => {
    const template = catalogTemplateRecord("digest", {
      required_accounts: [
        { scope: "slack-api", permission: "slack-read-all" },
        { scope: "gmail-api", permission: "gmail-read" },
        { scope: "slack-api", permission: "slack-write" },
        { scope: "slack-api", permission: "slack-read-all" },
      ],
      needs_ai: true,
      required_secrets: ["OPENWEATHER_API_KEY"],
      apt_packages: ["poppler-utils", "ffmpeg"],
    });
    expect(templateRequirements(template)).toEqual([
      { label: "Connect slack-api", detail: "slack-read-all, slack-write" },
      { label: "Connect gmail-api", detail: "gmail-read" },
      { label: "An AI model", detail: "it reasons over what it reads" },
      { label: "OPENWEATHER_API_KEY", detail: "a key you supply" },
      { label: "System packages", detail: "poppler-utils, ffmpeg" },
    ]);
  });

  it("is empty for a template that needs nothing", () => {
    expect(templateRequirements(catalogTemplateRecord("plain"))).toEqual([]);
  });

  it("lists what an app asks for the same way", () => {
    const app = catalogAppRecord("weather-desk", {
      required_accounts: [{ scope: "slack-api", permission: "slack-read-all" }],
      needs_ai: true,
      required_secrets: ["OPENWEATHER_API_KEY"],
      apt_packages: ["ffmpeg"],
    });
    expect(templateRequirements(app)).toEqual([
      { label: "Connect slack-api", detail: "slack-read-all" },
      { label: "An AI model", detail: "it reasons over what it reads" },
      { label: "OPENWEATHER_API_KEY", detail: "a key you supply" },
      { label: "System packages", detail: "ffmpeg" },
    ]);
    expect(templateRequirements(catalogAppRecord("plain"))).toEqual([]);
  });
});

describe("the seeded messages", () => {
  it("adopt with the skill's command, and create a workspace with a plain request naming the repository", () => {
    expect(adoptTemplateUrlMessage("https://github.com/someone/digest")).toBe(
      "/use-template https://github.com/someone/digest",
    );
    const create = createWorkspaceFromTemplateUrlMessage("https://github.com/someone/digest");
    expect(create).toContain("from the template at https://github.com/someone/digest");
    expect(create).toContain("imbue-studio skill");
  });
});

describe("requirementsForRepository", () => {
  const templates = [
    catalogTemplateRecord("digest", {
      repository_url: "https://github.com/Someone/Digest",
      needs_ai: true,
    }),
  ];

  it("finds the catalog's entry for a repository however its URL is spelled, and lists what it needs", () => {
    expect(requirementsForRepository(templates, "https://github.com/someone/digest.git/")).toEqual([
      { label: "An AI model", detail: "it reasons over what it reads" },
    ]);
  });

  it("is empty for a repository the catalog does not list, or for an app not published yet", () => {
    expect(requirementsForRepository(templates, "https://github.com/someone/other")).toEqual([]);
    expect(requirementsForRepository(templates, "")).toEqual([]);
  });
});
