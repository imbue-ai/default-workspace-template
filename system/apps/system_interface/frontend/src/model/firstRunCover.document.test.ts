// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { FIRST_RUN_PROVIDER_APP_META_TAG, firstRunProviderAppInDocument } from "./firstRunCover";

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
});
