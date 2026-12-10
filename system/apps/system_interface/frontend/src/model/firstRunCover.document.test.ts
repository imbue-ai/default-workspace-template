// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import {
  FIRST_RUN_PROVIDER_APP_META_TAG,
  firstRunProviderAppInDocument,
  firstRunProviderOriginInDocument,
} from "./firstRunCover";
import { windowPageUrl } from "./pageUrl";

function nameInDocument(content: string): void {
  const tag = document.createElement("meta");
  tag.setAttribute("name", FIRST_RUN_PROVIDER_APP_META_TAG);
  tag.setAttribute("content", content);
  document.head.appendChild(tag);
}

describe("the app the shell's page names as owing the first run's provider page", () => {
  afterEach(() => {
    document.head.innerHTML = "";
  });

  it("is none for a page that names none", () => {
    expect(firstRunProviderAppInDocument()).toBeNull();
  });

  it("is the app the backend named, by what its origin is found from", () => {
    nameInDocument(JSON.stringify({ name: "chat", label: "chat-8aznofir", url: "http://localhost:8010" }));

    expect(firstRunProviderAppInDocument()).toEqual({
      name: "chat",
      label: "chat-8aznofir",
      url: "http://localhost:8010",
    });
  });

  it.each([
    ["text that is no JSON", "chat"],
    ["JSON that is no object", '"chat"'],
    ["an object with no URL", JSON.stringify({ name: "chat", label: "chat-8aznofir" })],
    ["a label that is no text", JSON.stringify({ name: "chat", label: 7, url: "http://localhost:8010" })],
  ])("is none for %s", (_what, content) => {
    nameInDocument(content);

    expect(firstRunProviderAppInDocument()).toBeNull();
  });

  it("has no origin on a page that names none", () => {
    expect(firstRunProviderOriginInDocument("127.0.0.1:8000", "http:")).toBeNull();
  });

  it.each([
    ["a registered URL that is none", "127.0.0.1:8000", { name: "chat", label: "chat-8aznofir", url: "not a url" }],
    [
      "a label that makes no host",
      "shell-ab12.host-0123abcd.localhost:8421",
      { name: "chat", label: "chat 8aznofir", url: "http://localhost:8010" },
    ],
  ])("has no origin for %s", (_what, host, app) => {
    nameInDocument(JSON.stringify(app));

    expect(firstRunProviderOriginInDocument(host, "http:")).toBeNull();
  });

  it.each([
    ["a host with no workspace coordinate, from its registered URL", "127.0.0.1:8000", "http://localhost:8010"],
    [
      "a workspace host, from its label",
      "shell-ab12.host-0123abcd.localhost:8421",
      "http://chat-8aznofir.host-0123abcd.localhost:8421",
    ],
  ])("has the origin a window of it loads under on %s", (_what, host, origin) => {
    const app = { name: "chat", label: "chat-8aznofir", url: "http://localhost:8010/" };
    nameInDocument(JSON.stringify(app));

    expect(firstRunProviderOriginInDocument(host, "http:")).toBe(origin);
    // What a frame of the app reports the step under: were the two to differ, that report would reload the cover.
    expect(new URL(windowPageUrl(app, "/?chat=1", host, "http:")).origin).toBe(origin);
  });
});
