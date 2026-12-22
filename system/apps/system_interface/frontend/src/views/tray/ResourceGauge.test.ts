// @vitest-environment jsdom
import "../../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import { viewFromWire, type ResourceGaugeView } from "../../model/resourceGauge";
import { mountMenuRows } from "../../testing/menuRows";
import { resourceCardRows, type ResourceCardAttrs } from "./ResourceCard";
import { ResourceGauge, type ResourceGaugeAttrs } from "./ResourceGauge";

const GIB = 1024 ** 3;
const DISK_ALERT = { resource: "disk", severity: "warning", headline: "Disk space is low", detail: "3.2 GB left" };
const CPU_ALERT = {
  resource: "cpu",
  severity: "warning",
  headline: "CPU is busy",
  detail: "95% in use over the last five minutes",
};
const MEMORY_ALERT = { resource: "memory", severity: "warning", headline: "Memory is nearly full", detail: "0.4 GB" };

function gaugeView(overrides: Record<string, unknown> = {}): ResourceGaugeView {
  return viewFromWire({
    settings: { visibility: "always", disk_warning_free_gb: 5 },
    readings: {
      cpu: { percent: 12, recent_percent: 10, cores: 4 },
      memory: { used_bytes: 2 * GIB, free_bytes: 6 * GIB, total_bytes: 8 * GIB },
      disk: { used_bytes: 40 * GIB, free_bytes: 60 * GIB, total_bytes: 100 * GIB, seconds_to_full: null },
    },
    alerts: [],
    recent_stops: [],
    ...overrides,
  });
}

function render(overrides: Partial<ResourceGaugeAttrs> = {}): HTMLElement {
  const attrs: ResourceGaugeAttrs = {
    view: gaugeView(),
    isStale: false,
    onOpen: vi.fn(),
    onContextMenu: vi.fn(),
    cardTrigger: {},
    ...overrides,
  };
  return mountView(() => m("div", m(ResourceGauge, attrs)));
}

function renderCard(overrides: Partial<ResourceCardAttrs> = {}): HTMLElement {
  const attrs: ResourceCardAttrs = {
    view: gaugeView(),
    isStale: false,
    now: new Date("2026-11-12T12:00:00Z"),
    canChangeSettings: true,
    onOpen: vi.fn(),
    onOpenSettings: vi.fn(),
    ...overrides,
  };
  return mountMenuRows(() => resourceCardRows(attrs));
}

function barOf(root: HTMLElement, resource: string): HTMLButtonElement {
  return root.querySelector(`[data-resource-gauge-bar="${resource}"]`) as HTMLButtonElement;
}

afterEach(unmountViews);

describe("ResourceGauge", () => {
  it("draws a bar per resource when always shown, and opens the resource's view on a click", () => {
    const onOpen = vi.fn();
    const root = render({ onOpen });
    expect(barOf(root, "cpu").textContent).toBe("CPU");
    expect(barOf(root, "memory").textContent).toBe("RAM");
    expect(barOf(root, "disk").getAttribute("aria-label")).toBe("Disk: 60 GB left");
    const diskFill = barOf(root, "disk").querySelector("[data-meter-fill]") as HTMLElement;
    expect(diskFill.style.width).toBe("40%");
    expect(root.querySelector("[data-resource-gauge-alert]")).toBeNull();
    barOf(root, "disk").click();
    expect(onOpen).toHaveBeenCalledWith("disk");
  });

  it("draws nothing before the gauge arrives, or when shown only during a warning and none is raised", () => {
    expect(render({ view: null }).querySelector("[data-resource-gauge]")).toBeNull();
    const quiet = gaugeView({ settings: { visibility: "when_warning" } });
    expect(render({ view: quiet }).querySelector("[data-resource-gauge]")).toBeNull();
  });

  it("says a warning in words, with no bars unless they are always shown", () => {
    const onOpen = vi.fn();
    const view = gaugeView({ settings: { visibility: "when_warning" }, alerts: [DISK_ALERT, MEMORY_ALERT] });
    const root = render({ view, onOpen });
    const alert = root.querySelector("[data-resource-gauge-alert]") as HTMLButtonElement;
    expect(alert.textContent).toBe("!Disk space is low+1");
    expect(alert.getAttribute("aria-label")).toBe("Disk space is low: 3.2 GB left");
    expect(alert.dataset.severity).toBe("warning");
    expect(root.querySelector("[data-resource-gauge-bar]")).toBeNull();
    alert.click();
    expect(onOpen).toHaveBeenCalledWith("disk");
  });

  it("draws a CPU warning as the CPU bar alone, beside any pill for the others", () => {
    const onOpen = vi.fn();
    const cpuOnly = gaugeView({ settings: { visibility: "when_warning" }, alerts: [CPU_ALERT] });
    const root = render({ view: cpuOnly, onOpen });
    expect(root.querySelector("[data-resource-gauge-alert]")).toBeNull();
    expect(root.querySelectorAll("[data-resource-gauge-bar]")).toHaveLength(1);
    expect(barOf(root, "cpu").textContent).toBe("CPU !");
    expect(barOf(root, "cpu").dataset.level).toBe("warning");
    expect(barOf(root, "cpu").getAttribute("aria-label")).toBe(
      "CPU: CPU is busy, 95% in use over the last five minutes",
    );
    barOf(root, "cpu").click();
    expect(onOpen).toHaveBeenCalledWith("cpu");

    const both = gaugeView({ settings: { visibility: "when_warning" }, alerts: [DISK_ALERT, CPU_ALERT] });
    const mixed = render({ view: both });
    const pill = mixed.querySelector("[data-resource-gauge-alert]") as HTMLElement;
    expect(pill.textContent).toBe("!Disk space is low");
    expect(
      [...mixed.querySelectorAll("[data-resource-gauge-bar]")].map((bar) =>
        bar.getAttribute("data-resource-gauge-bar"),
      ),
    ).toEqual(["cpu"]);

    expect(render({ view: cpuOnly, isStale: true }).querySelector("[data-resource-gauge]")).toBeNull();
  });

  it("marks an alerting bar in its label as well as its colour", () => {
    const root = render({ view: gaugeView({ alerts: [DISK_ALERT] }) });
    expect(barOf(root, "disk").textContent).toBe("Disk !");
    expect(barOf(root, "disk").dataset.level).toBe("warning");
    expect(barOf(root, "memory").dataset.level).toBe("normal");
  });

  it("draws a gauge that stopped updating as empty bars and no warning", () => {
    const root = render({ view: gaugeView({ alerts: [DISK_ALERT] }), isStale: true });
    expect(root.querySelector("[data-resource-gauge-alert]")).toBeNull();
    expect(barOf(root, "disk").dataset.level).toBe("unknown");
    expect(barOf(root, "disk").getAttribute("aria-label")).toBe("Disk: not updating");
    expect(barOf(root, "disk").querySelector("[data-meter-fill]")).toBeNull();
    expect(barOf(root, "disk").querySelector("[role='meter']")?.getAttribute("aria-valuetext")).toBe("Unknown");
    const hidden = gaugeView({ settings: { visibility: "when_warning" }, alerts: [DISK_ALERT] });
    expect(render({ view: hidden, isStale: true }).querySelector("[data-resource-gauge]")).toBeNull();
  });

  it("opens its card on hover, and leaves a right-click to the shell's element menu", () => {
    const onContextMenu = vi.fn();
    const onmouseenter = vi.fn();
    const onmouseleave = vi.fn();
    const root = render({ onContextMenu, cardTrigger: { onmouseenter, onmouseleave } });
    const gauge = root.querySelector("[data-resource-gauge]") as HTMLElement;
    gauge.dispatchEvent(new MouseEvent("mouseenter"));
    expect(onmouseenter).toHaveBeenCalledTimes(1);
    gauge.dispatchEvent(new MouseEvent("mouseleave"));
    expect(onmouseleave).toHaveBeenCalledTimes(1);
    const rightClick = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
    gauge.dispatchEvent(rightClick);
    expect(onContextMenu).toHaveBeenCalledTimes(1);
    expect(rightClick.defaultPrevented).toBe(false);
  });
});

describe("resourceCardRows", () => {
  function rowOf(root: HTMLElement, resource: string): HTMLButtonElement {
    return root.querySelector(`[data-resource-card-row="${resource}"]`) as HTMLButtonElement;
  }

  it("lists what each resource has left, disk first, and opens its view on a click", () => {
    const onOpen = vi.fn();
    const root = renderCard({ onOpen });
    const rows = [...root.querySelectorAll("[data-resource-card-row]")].map((row) => row.textContent);
    expect(rows).toEqual([
      "Disk60 GB leftof 100 GB",
      "Memory6.0 GB leftof 8.0 GB",
      "CPU88% free12% of 4 cores in use",
    ]);
    rowOf(root, "memory").click();
    expect(onOpen).toHaveBeenCalledWith("memory");
  });

  it("says a warning and the time to full in the resource's row", () => {
    const view = gaugeView({
      readings: {
        cpu: null,
        memory: null,
        disk: { used_bytes: 97 * GIB, free_bytes: 3 * GIB, total_bytes: 100 * GIB, seconds_to_full: 600 },
      },
      alerts: [DISK_ALERT],
    });
    const root = renderCard({ view });
    expect(rowOf(root, "disk").textContent).toBe(
      "Disk3.0 GB leftof 100 GB, full in about 10 minutes! Disk space is low",
    );
    expect(rowOf(root, "disk").dataset.severity).toBe("warning");
    expect(rowOf(root, "memory").textContent).toBe("MemoryNo reading");
  });

  it("lists the programs stopped to free memory, and says nothing of them when there are none", () => {
    expect(renderCard().querySelector('[data-menu-part="section"]')).toBeNull();
    unmountViews();
    const onOpen = vi.fn();
    const view = gaugeView({ recent_stops: [{ at: "2026-11-12T11:48:00.000000Z", what: "a chat's agent" }] });
    const root = renderCard({ view, onOpen });
    expect(root.querySelector('[data-menu-part="section"]')?.textContent).toBe("Stopped to free memory");
    const stop = root.querySelector("[data-menu-row^='stop:']") as HTMLElement;
    expect(stop.textContent).toBe("A chat's agent12 min ago");
    (stop.querySelector("button") as HTMLButtonElement).click();
    expect(onOpen).toHaveBeenCalledWith("memory");
  });

  it("offers the settings to the owner alone, and says so when the gauge stopped updating", () => {
    const onOpenSettings = vi.fn();
    const root = renderCard({ onOpenSettings });
    (root.querySelector('[data-menu-row="settings"]') as HTMLButtonElement).click();
    expect(onOpenSettings).toHaveBeenCalledTimes(1);
    unmountViews();
    expect(renderCard({ canChangeSettings: false }).querySelector('[data-menu-row="settings"]')).toBeNull();

    unmountViews();
    const stale = renderCard({ isStale: true, view: gaugeView({ alerts: [DISK_ALERT] }) });
    expect(rowOf(stale, "disk").textContent).toBe("DiskNot updating");
  });
});
