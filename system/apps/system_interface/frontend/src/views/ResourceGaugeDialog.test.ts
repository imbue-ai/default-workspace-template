// @vitest-environment jsdom
import "../testing/dom";
import { mountView, unmountViews } from "@imbue/workspace-ui/src/testing/mount";
import m from "mithril";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ResourceGaugeSettings } from "../model/resourceGauge";
import { refusedWith } from "../testing/failures";
import { ResourceGaugeDialog, parseLevelText } from "./ResourceGaugeDialog";

const SETTINGS: ResourceGaugeSettings = {
  visibility: "when_warning",
  diskWarningFreeGb: 5,
  memoryWarningPercent: null,
  cpuWarningPercent: null,
};

afterEach(unmountViews);

function card(): HTMLElement {
  return document.querySelector("[data-resource-gauge-dialog]") as HTMLElement;
}

function levelInput(resource: string): HTMLInputElement {
  return card().querySelector(`[data-gauge-warning-level="${resource}"]`) as HTMLInputElement;
}

function typeInto(input: HTMLInputElement, value: string): void {
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function check(resource: string, isChecked: boolean): void {
  const input = card().querySelector(`[data-gauge-warning-enabled="${resource}"]`) as HTMLInputElement;
  input.checked = isChecked;
  input.dispatchEvent(new Event("change", { bubbles: true }));
  m.redraw.sync();
}

async function save(): Promise<void> {
  m.redraw.sync();
  (card().querySelector(".resource-gauge-save") as HTMLButtonElement).click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  m.redraw.sync();
}

function mount(
  onSave: (settings: ResourceGaugeSettings) => Promise<void>,
  onClose: () => void = vi.fn(),
  onFailure: (whatFailed: string, error: unknown) => void = vi.fn(),
): void {
  mountView(() => m(ResourceGaugeDialog, { settings: SETTINGS, onFailure, onSave, onClose }));
}

describe("ResourceGaugeDialog", () => {
  it("saves the visibility and the warning levels the user chose, then closes", async () => {
    const onSave = vi.fn<(settings: ResourceGaugeSettings) => Promise<void>>().mockResolvedValue();
    const onClose = vi.fn();
    mount(onSave, onClose);
    expect(levelInput("disk").value).toBe("5");
    expect(levelInput("memory").disabled).toBe(true);
    (card().querySelector('[data-gauge-visibility="always"]') as HTMLButtonElement).click();
    check("memory", true);
    typeInto(levelInput("memory"), "85");
    typeInto(levelInput("disk"), "2.5");
    await save();
    expect(onSave).toHaveBeenCalledWith({
      visibility: "always",
      diskWarningFreeGb: 2.5,
      memoryWarningPercent: 85,
      cpuWarningPercent: null,
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("refuses a level out of range under the field, with no remedies and nothing toasted, and turns a warning off", async () => {
    const onSave = vi.fn<(settings: ResourceGaugeSettings) => Promise<void>>().mockResolvedValue();
    const onFailure = vi.fn();
    mount(onSave, vi.fn(), onFailure);
    typeInto(levelInput("disk"), "0.1");
    await save();
    expect(onSave).not.toHaveBeenCalled();
    expect(onFailure).not.toHaveBeenCalled();
    const fieldError = card().querySelector("[data-gauge-error]");
    expect(fieldError?.textContent).toContain("0.5 to 500 GB");
    expect(fieldError?.getAttribute("role")).toBe("alert");
    expect(card().textContent).not.toContain("Ask an agent");
    expect(card().querySelector(".see-details")).toBeNull();
    check("disk", false);
    await save();
    expect(onSave).toHaveBeenCalledWith({ ...SETTINGS, diskWarningFreeGb: null });
  });

  it("hands a failed save to the shell to toast, draws nothing of it, stays open, and saves again on Save", async () => {
    const refusal = refusedWith(500, { detail: "cannot write shell state file" });
    const onSave = vi
      .fn<(settings: ResourceGaugeSettings) => Promise<void>>()
      .mockRejectedValueOnce(refusal)
      .mockResolvedValue();
    const onClose = vi.fn();
    const onFailure = vi.fn();
    mount(onSave, onClose, onFailure);
    await save();
    expect(onFailure).toHaveBeenCalledWith("The resource gauge settings couldn't be saved", refusal);
    expect(card().querySelector("[data-gauge-error], [role=alert], .see-details")).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    await save();
    expect(onSave).toHaveBeenCalledTimes(2);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("reads a typed level as GB for the disk and a whole percentage for memory and CPU", () => {
    expect(parseLevelText("disk", " 2.5 ")).toBe(2.5);
    expect(parseLevelText("disk", "0.4")).toBeNull();
    expect(parseLevelText("disk", "501")).toBeNull();
    expect(parseLevelText("disk", "five")).toBeNull();
    expect(parseLevelText("memory", "90")).toBe(90);
    expect(parseLevelText("memory", "9.5")).toBeNull();
    expect(parseLevelText("cpu", "49")).toBeNull();
    expect(parseLevelText("cpu", "")).toBeNull();
  });
});
