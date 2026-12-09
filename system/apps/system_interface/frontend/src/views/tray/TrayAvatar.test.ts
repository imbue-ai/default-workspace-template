// @vitest-environment jsdom
import "../../testing/dom";
import { describe, expect, it } from "vitest";
import m from "mithril";
import { rosterParticipantRecord } from "../../testing/records";
import { TrayAvatar } from "./TrayAvatar";

describe("TrayAvatar", () => {
  function draw(root: HTMLElement, pictureUrl: string | null): void {
    const entry = rosterParticipantRecord("user:user-bob-4471", {
      display_name: "Bob",
      is_connected: true,
      profile_picture_url: pictureUrl,
    });
    m.render(root, m(TrayAvatar, { entry, sizePx: 32, isFaded: false }));
  }

  it("treats an empty picture URL as no picture and draws the monogram", () => {
    const root = document.createElement("div");
    draw(root, "");
    expect(root.querySelector("img")).toBeNull();
    expect(root.textContent).toBe("B");
  });

  it("sits the monogram on the person's colour with text picked for it, and a picture on no colour", () => {
    const root = document.createElement("div");
    draw(root, null);
    const monogram = root.querySelector<HTMLElement>("[data-tray-avatar='person']");
    expect(monogram?.style.getPropertyValue("--fill-color")).not.toBe("");
    expect(monogram?.className).toContain("bg-fill text-content-on-fill");

    draw(root, "https://accounts.example.com/bob.png");
    const pictured = root.querySelector<HTMLElement>("[data-tray-avatar='person']");
    expect(pictured?.style.getPropertyValue("--fill-color")).toBe("");
    expect(pictured?.className).not.toContain("bg-fill");
  });

  it("draws a visiting agent as a square tile with no colour, and fades an entry that is not here", () => {
    const root = document.createElement("div");
    const agent = rosterParticipantRecord("agent:scout", { kind: "visiting_agent", display_name: "Scout" });
    m.render(root, m(TrayAvatar, { entry: agent, sizePx: 32, isFaded: true }));
    const tile = root.querySelector<HTMLElement>("[data-tray-avatar='visiting-agent']");
    expect(tile?.textContent).toBe("S");
    expect(tile?.classList.contains("rounded-squircle")).toBe(true);
    expect(tile?.style.getPropertyValue("--fill-color")).toBe("");
    expect(tile?.classList.contains("opacity-disabled")).toBe(true);
  });

  it("falls back to the monogram when the picture fails to load, and tries a new URL afresh", () => {
    const root = document.createElement("div");
    draw(root, "https://accounts.example.com/gone.png");
    root.querySelector("img")?.dispatchEvent(new Event("error"));
    draw(root, "https://accounts.example.com/gone.png");
    expect(root.querySelector("img")).toBeNull();
    expect(root.textContent).toBe("B");

    draw(root, "https://accounts.example.com/new.png");
    expect(root.querySelector("img")?.getAttribute("src")).toBe("https://accounts.example.com/new.png");
  });
});
