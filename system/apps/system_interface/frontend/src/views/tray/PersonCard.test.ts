// @vitest-environment jsdom
import "../../testing/dom";
import { unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import { mountMenuRows } from "../../testing/menuRows";

import { afterEach, describe, expect, it, vi } from "vitest";

import { STANDARD_WINDOW_SETTINGS } from "../../model/records";
import { appRecord, clientRecord, desktopRecord, rosterParticipantRecord, windowRecord } from "../../testing/records";
import { desktopOfPerson, lookingAtOf, personCardRows } from "./PersonCard";
import type { PersonCardAttrs } from "./PersonCard";
import { shownText } from "../../testing/shownText";

const NOW = new Date("2026-10-25T12:00:00Z");
const bob = rosterParticipantRecord("user:user-bob-4471", {
  display_name: "Bob",
  is_connected: true,
  last_input_at: "2026-10-25T11:59:50Z",
});
const josh = rosterParticipantRecord("user:user-josh-0001", {
  display_name: "Josh",
  is_owner: true,
  is_connected: true,
});
const files = appRecord("files");
const work = desktopRecord("work", {
  name: "Work",
  windows: [windowRecord("win-1", "files", "/reports", { title: "Reports" }), windowRecord("win-2", "chat", "/")],
});
const home = desktopRecord("home", { name: "Home" });

function render(overrides: Partial<PersonCardAttrs> = {}): HTMLElement {
  const attrs: PersonCardAttrs = {
    entry: bob,
    isOwn: false,
    now: NOW,
    clients: [clientRecord("bob-laptop", { participant: bob.key, active_desktop: "work", shown: ["win-1", "win-2"] })],
    desktops: [home, work],
    apps: [files],
    activeDesktopId: "home",
    onOpenDesktop: vi.fn(),
    onNewDesktop: vi.fn(),
    ...overrides,
  };
  return mountMenuRows(() => personCardRows(attrs));
}

afterEach(() => {
  unmountViews();
});

describe("lookingAtOf", () => {
  it("reads the top shown window of the newest connected client of theirs, and the owner's clients under either key", () => {
    const older = clientRecord("bob-phone", {
      participant: bob.key,
      active_desktop: "home",
      last_seen: "2026-10-25T10:00:00Z",
      shown: [],
    });
    const newer = clientRecord("bob-laptop", {
      participant: bob.key,
      active_desktop: "work",
      last_seen: "2026-10-25T11:00:00Z",
      shown: ["win-2", "win-1"],
    });
    expect(lookingAtOf(bob, [older, newer], [home, work], [files])?.window.id).toBe("win-2");
    expect(lookingAtOf(bob, [older], [home, work], [files])).toBeNull();
    const unsharedOwner = clientRecord("laptop", { participant: "owner", active_desktop: "work", shown: ["win-1"] });
    expect(lookingAtOf(josh, [unsharedOwner], [home, work], [files])?.window.id).toBe("win-1");
    expect(lookingAtOf(bob, [unsharedOwner], [home, work], [files])).toBeNull();
  });
});

describe("desktopOfPerson", () => {
  it("reads the active desktop of their newest connected client, and none while no client of theirs is connected", () => {
    const stale = clientRecord("bob-phone", {
      participant: bob.key,
      active_desktop: "home",
      last_seen: "2026-10-25T11:30:00Z",
      is_connected: false,
    });
    const live = clientRecord("bob-laptop", {
      participant: bob.key,
      active_desktop: "work",
      last_seen: "2026-10-25T11:00:00Z",
      is_connected: true,
    });
    expect(desktopOfPerson(bob, [stale, live])).toBe("work");
    expect(desktopOfPerson(bob, [stale])).toBeNull();
    expect(desktopOfPerson(josh, [live])).toBeNull();
  });
});

describe("personCardRows", () => {
  it("marks the desktop they are on, beside the viewer's own mark when both apply, and marks none on your own card", () => {
    const bobs = desktopRecord("bob", { name: "Bob's desk", owner: bob.key });
    const other = desktopRecord("bob-2", { name: "Bob's other desk", owner: bob.key });
    const onBobs = clientRecord("bob-laptop", { participant: bob.key, active_desktop: "bob", shown: [] });
    const root = render({ desktops: [home, bobs, other], clients: [onBobs], activeDesktopId: "bob-2" });
    expect(root.querySelector("[data-tray-card-there='bob']")?.textContent).toBe("There now");
    expect(root.querySelector("[data-tray-card-there='bob-2']")).toBeNull();
    expect(root.querySelector('[data-menu-row="desktop:bob-2"]')?.textContent).toContain("Viewing");
    unmountViews();
    const both = render({ desktops: [home, bobs], clients: [onBobs], activeDesktopId: "bob" });
    const row = both.querySelector('[data-menu-row="desktop:bob"]');
    expect(row?.textContent).toContain("There now");
    expect(row?.textContent).toContain("Viewing");
    unmountViews();
    const own = render({
      entry: josh,
      isOwn: true,
      clients: [clientRecord("laptop", { participant: josh.key, active_desktop: "home", shown: [] })],
      desktops: [home, work],
      activeDesktopId: "work",
    });
    expect(own.querySelector("[data-tray-card-there]")).toBeNull();
  });

  it("shows the name, the status, what they are looking at with its app icon, and no desktops while they own none", () => {
    const root = render();
    expect(root.querySelector("[data-tray-card-name]")?.textContent).toBe("Bob");
    expect(root.querySelector("[data-tray-card-status]")?.textContent).toBe("Active");
    expect(root.querySelector("[data-tray-card-looking='win-1']")?.textContent).toContain("Reports");
    expect(root.querySelector("[data-tray-card-looking='win-1']")?.textContent).toContain("Looking at");
    expect(root.querySelector('[data-menu-part="section"]')).toBeNull();
    expect(root.querySelector("[data-tray-card-domain]")).toBeNull();
  });

  it("draws a preview frame's outline for the window they are looking at when it is one", () => {
    const sketch = appRecord("files", { window: { ...STANDARD_WINDOW_SETTINGS, title_bar: "preview" } });
    expect(render().querySelector("[data-tray-card-looking='win-1'] [data-preview-outline]")).toBeNull();
    const work = desktopRecord("work", {
      name: "Work",
      windows: [windowRecord("win-1", "files", "/reports", { title: "Sketch: Reports" })],
    });
    const root = render({ apps: [sketch], desktops: [home, work] });
    const looking = root.querySelector("[data-tray-card-looking='win-1']");
    expect(looking?.querySelector("[data-preview-outline]")).not.toBeNull();
    // Beside the outline the line shows the name alone; the kind is still read out.
    expect(shownText(looking)).toBe("Looking atReports");
    expect(looking?.textContent).toContain("Sketch: Reports");
  });

  it("says a person a domain grant admitted is here through their domain", () => {
    const dana = rosterParticipantRecord("user:user-dana-7720", {
      display_name: "Dana",
      email: "dana@partner.org",
      is_admitted_by_domain: true,
    });
    const root = render({ entry: dana, clients: [] });
    expect(root.querySelector("[data-tray-card-domain]")?.textContent).toBe("Here through partner.org");
    unmountViews();
    const unnamed = rosterParticipantRecord("user:user-x", { email: null, is_admitted_by_domain: true });
    expect(render({ entry: unnamed, clients: [] }).querySelector("[data-tray-card-domain]")?.textContent).toBe(
      "Here through a domain grant",
    );
  });

  it("lists the desktops a person owns, marks the one the viewer is on, and goes to one on a click", () => {
    const onOpenDesktop = vi.fn();
    const bobs = desktopRecord("bob", { name: "Bob's desk", owner: bob.key });
    const root = render({ desktops: [home, work, bobs], activeDesktopId: "bob", onOpenDesktop });
    const rows = Array.from(root.querySelectorAll<HTMLElement>("[data-menu-row^='desktop:']"));
    expect(rows.map((row) => row.getAttribute("data-menu-row"))).toEqual(["desktop:bob"]);
    expect(root.querySelector('[data-menu-part="section"]')?.textContent).toBe("Bob's desktops");
    expect(rows[0].textContent).toContain("Viewing");
    (rows[0].querySelector("button") as HTMLElement).click();
    expect(onOpenDesktop).toHaveBeenCalledWith("bob");
    expect(root.querySelector('[data-menu-row="new-desktop"]')).toBeNull();
  });

  it("lists your own desktops (the keyless ones, for the owner), marks the one you are on, switches on a click, and ends with New desktop", () => {
    const onOpenDesktop = vi.fn();
    const onNewDesktop = vi.fn();
    const bobs = desktopRecord("bob", { owner: bob.key });
    const root = render({
      entry: josh,
      isOwn: true,
      clients: [],
      desktops: [home, bobs, work],
      onOpenDesktop,
      onNewDesktop,
    });
    expect(root.querySelector("[data-tray-card-name]")?.textContent).toBe("Josh (you)");
    const rows = Array.from(root.querySelectorAll<HTMLElement>("[data-menu-row^='desktop:']"));
    expect(rows.map((row) => row.getAttribute("data-menu-row"))).toEqual(["desktop:home", "desktop:work"]);
    expect(rows[0].textContent).toContain("Viewing");
    expect(rows[1].textContent).not.toContain("Viewing");
    (rows[1].querySelector("button") as HTMLElement).click();
    expect(onOpenDesktop).toHaveBeenCalledWith("work");
    (root.querySelector('[data-menu-row="new-desktop"]') as HTMLElement).click();
    expect(onNewDesktop).toHaveBeenCalledTimes(1);
  });

  it("reads You with a silhouette for the owner of an unshared workspace, and Visiting agent with no desktops for a visiting agent", () => {
    const anonymous = rosterParticipantRecord("owner", { display_name: "Owner", is_owner: true, is_connected: true });
    const anonymousCard = render({ entry: anonymous, isOwn: true, clients: [] });
    expect(anonymousCard.querySelector("[data-tray-card-name]")?.textContent).toBe("You");
    expect(anonymousCard.querySelector("[data-tray-avatar='owner']")).not.toBeNull();
    expect(anonymousCard.querySelector("[data-tray-avatar='owner']")?.textContent).toBe("");
    unmountViews();
    const seer = rosterParticipantRecord("agent:agent-7", {
      kind: "visiting_agent",
      display_name: "Seer",
      is_connected: true,
    });
    const root = render({ entry: seer, clients: [] });
    expect(root.querySelector("[data-tray-card-status]")?.textContent).toBe("Visiting agent · Active");
    expect(root.querySelector('[data-menu-part="section"]')).toBeNull();
    expect(root.querySelector("[data-tray-card-looking]")).toBeNull();
  });
});
