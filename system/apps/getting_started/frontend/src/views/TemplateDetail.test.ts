import { describe, expect, it } from "vitest";

import { appListing, templateListing } from "../models/TemplateCatalog";
import { catalogAppRecord, catalogTemplateRecord } from "../testing/records";
import {
  adoptTemplateMessage,
  createMachineFromTemplateMessage,
  createWorkspaceWithAppMessage,
  installAppMessage,
  listingActions,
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
  it("adopt with the skill's command, and create a machine with a plain request naming the repository", () => {
    const template = catalogTemplateRecord("digest");
    expect(adoptTemplateMessage(template)).toBe("/use-template https://github.com/someone/digest");
    expect(createMachineFromTemplateMessage(template)).toContain("https://github.com/someone/digest");
  });

  it("install an app with the install skill's command, and create a workspace with a request naming the app's repository", () => {
    const app = catalogAppRecord("weather-desk");
    expect(installAppMessage(app)).toBe("/install-app https://github.com/someone/weather-desk");
    expect(createWorkspaceWithAppMessage(app)).toBe(
      "Please create a new Imbue Studio workspace for me with the app at https://github.com/someone/weather-desk " +
        "installed in it (the imbue-studio skill can create one). Walk me through anything it needs from me, like " +
        "permissions or accounts, and tell me when it is ready.",
    );
    // The request is the template one with the app in the template's place: it never calls the app a template.
    expect(createWorkspaceWithAppMessage(app)).not.toContain("template");
    expect(createMachineFromTemplateMessage(catalogTemplateRecord("digest"))).toBe(
      "Please create a new Imbue Studio workspace for me from the template at https://github.com/someone/digest " +
        "(the imbue-studio skill can create one). Walk me through anything it needs from me, like " +
        "permissions or accounts, and tell me when it is ready.",
    );
  });
});

describe("listingActions", () => {
  it("offers a template's two actions and an app's two actions, the one for this workspace first", () => {
    expect(listingActions(templateListing(catalogTemplateRecord("digest"))).map((action) => action.label)).toEqual([
      "Make it mine",
      "Create a new workspace from this",
    ]);
    const app = catalogAppRecord("weather-desk");
    expect(listingActions(appListing(app))).toEqual([
      { label: "Add to this workspace", marker: "new-tab-app-install", message: installAppMessage(app) },
      {
        label: "Create a new workspace with this",
        marker: "new-tab-app-create-workspace",
        message: createWorkspaceWithAppMessage(app),
      },
    ]);
  });
});
