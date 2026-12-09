import { describe, expect, it } from "vitest";
import { statusDotClass } from "./activityDot";
import { cardClass, tileClass } from "./Card";
import { BARE_INPUT_CLASS, FIELD_ERROR_CLASS, FIELD_HELP_CLASS, fieldShellClass, inputClass } from "./Input";
import { menuRowClass } from "./menu";
import { bannerClass } from "./notice";
import { LIST_ROW_CLASS, listRowClass } from "./page";

function classes(value: string): string[] {
  return value.split(/\s+/).filter((name) => name !== "");
}

describe("listRowClass", () => {
  it("is the plain row by default", () => {
    expect(listRowClass()).toBe(LIST_ROW_CLASS);
    expect(listRowClass({ extra: "px-2" })).toBe(`${LIST_ROW_CLASS} px-2`);
  });

  it("holds the selected fill on the current row, with no hover or pressed fill", () => {
    const current = classes(listRowClass({ current: true }));
    expect(current).toContain("bg-surface-selected");
    expect(current).toContain("text-content");
    expect(current.some((name) => name.startsWith("hover:") || name.startsWith("active:"))).toBe(false);
  });
});

describe("menuRowClass", () => {
  it("keeps its one-line shape by default", () => {
    const row = classes(menuRowClass());
    expect(row).toEqual(expect.arrayContaining(["h-control-row", "items-center", "gap-2", "hover:bg-neutral-hover"]));
  });

  it("holds the selected fill in place of the hover", () => {
    const row = classes(menuRowClass({ selected: true }));
    expect(row).toContain("bg-surface-selected");
    expect(row).not.toContain("hover:bg-neutral-hover");
  });

  it("stacks its lines with no fixed height when multiline", () => {
    const row = classes(menuRowClass({ multiline: true }));
    expect(row).toEqual(expect.arrayContaining(["flex-col", "py-1.5"]));
    expect(row).not.toContain("h-control-row");
    expect(row).not.toContain("items-center");
  });
});

describe("statusDotClass", () => {
  it("fills an 8px dot with its tone", () => {
    expect(classes(statusDotClass("success"))).toEqual(
      expect.arrayContaining(["inline-block", "size-2", "rounded-full", "bg-surface-success-bold"]),
    );
    expect(statusDotClass("primary")).toContain("bg-surface-primary-bold");
    expect(statusDotClass("warning")).toContain("bg-surface-warning-bold");
    expect(statusDotClass("danger")).toContain("bg-surface-danger-bold");
    expect(statusDotClass("neutral")).toContain("bg-content-subtlest");
  });

  it("is a dashed ring with no fill when dashed, and 6px when small", () => {
    const dot = classes(statusDotClass("success", { dashed: true, size: "sm", extra: "ml-1" }));
    expect(dot).toEqual(expect.arrayContaining(["border-dashed", "size-1.5", "ml-1"]));
    expect(dot.some((name) => name.startsWith("bg-"))).toBe(false);
  });
});

describe("tileClass", () => {
  it("is a pressable raised card", () => {
    const tile = classes(tileClass());
    expect(tile).toEqual(
      expect.arrayContaining(["bg-surface-raised", "border-border", "hover:bg-neutral-hover", "focus-ring-gap"]),
    );
  });

  it("wears the selected edge and ring when chosen, in place of the default edge", () => {
    const tile = classes(tileClass({ selected: true }));
    expect(tile).toEqual(expect.arrayContaining(["border-border-selected", "ring-2", "ring-border-selected"]));
    expect(tile).not.toContain("border-border");
  });

  it("is a dashed edge on no surface when dashed, and does not hover when disabled", () => {
    const dashed = classes(tileClass({ dashed: true }));
    expect(dashed).toEqual(expect.arrayContaining(["border-dashed", "bg-transparent"]));
    expect(dashed).not.toContain("bg-surface-raised");
    const disabled = classes(tileClass({ disabled: true }));
    expect(disabled).toContain("opacity-disabled");
    expect(disabled).not.toContain("hover:bg-neutral-hover");
  });

  it("leaves cardClass as it was", () => {
    expect(cardClass()).toBe("card rounded-xl border border-border bg-surface-raised");
  });
});

describe("field recipes", () => {
  it("leaves the plain field as it was", () => {
    expect(inputClass()).toBe(
      "input block w-full px-3 type-body text-content placeholder:text-content-subtlest bg-surface-raised border border-border rounded-lg focus-ring-edge transition-[border-color] duration-base ease-out not-disabled:hover:border-border-strong aria-invalid:border-border-danger aria-invalid:hover:border-border-danger disabled:opacity-disabled disabled:cursor-not-allowed h-control-md",
    );
  });

  it("makes the inline field dense, with a real edge and focus ring and no height", () => {
    const field = classes(inputClass({ inline: true, withAction: true }));
    expect(field).toEqual(
      expect.arrayContaining(["rounded-sm", "px-1", "type-body", "border-border", "focus-ring-edge"]),
    );
    expect(field).not.toContain("h-control-md");
    expect(field).not.toContain("px-3");
    expect(field).not.toContain("pr-16");
  });

  it("puts the field's edge and focus ring on the shell, red when invalid", () => {
    const shell = classes(fieldShellClass({ extra: "pl-9" }));
    expect(shell).toEqual(
      expect.arrayContaining([
        "h-control-md",
        "rounded-lg",
        "border-border",
        "focus-within:outline-border-focused",
        "pl-9",
      ]),
    );
    const invalid = classes(fieldShellClass({ invalid: true }));
    expect(invalid).toEqual(expect.arrayContaining(["border-border-danger", "focus-within:outline-border-danger"]));
    expect(invalid).not.toContain("border-border");
  });

  it("gives the bare input and the lines under a field their text", () => {
    expect(classes(BARE_INPUT_CLASS)).toEqual(
      expect.arrayContaining(["min-w-0", "flex-1", "bg-transparent", "outline-none", "type-body"]),
    );
    expect(FIELD_ERROR_CLASS).toBe("type-caption mt-1 text-content-danger");
    expect(FIELD_HELP_CLASS).toBe("type-caption mt-1 text-content-subtle");
  });
});

describe("bannerClass", () => {
  it("is a row by default and a block when asked", () => {
    expect(classes(bannerClass("x", "warning"))).toEqual(expect.arrayContaining(["flex", "items-center"]));
    const block = classes(bannerClass("x", "warning", { block: true }));
    expect(block).not.toContain("flex");
    expect(block).not.toContain("items-center");
    expect(block).toEqual(expect.arrayContaining(["x", "px-3", "py-2", "type-body", "bg-surface-warning"]));
  });
});
