import { describe, expect, it } from "vitest";
import { activityDotClass, statusDotClass } from "./activityDot";
import { countPillClass } from "./Badge";
import { buttonClass } from "./Button";
import { cardClass, tileClass } from "./Card";
import { BARE_INPUT_CLASS, FIELD_ERROR_CLASS, FIELD_HELP_CLASS, fieldShellClass, inputClass } from "./Input";
import { TOOLTIP_CLASS, tooltipClass } from "./hoverTooltip";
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

describe("the options that fit a recipe to a harder case", () => {
  it("gives the field shell a touch height, a growing form, and a held ring", () => {
    expect(classes(fieldShellClass())).toEqual(expect.arrayContaining(["h-control-md", "items-center"]));
    const touch = classes(fieldShellClass({ touch: true }));
    expect(touch).toContain("h-control-touch");
    expect(touch).not.toContain("h-control-md");
    const growing = classes(fieldShellClass({ multiline: true }));
    expect(growing).toEqual(expect.arrayContaining(["min-h-control-md", "items-end", "py-1.5"]));
    expect(growing.some((name) => name.startsWith("h-control"))).toBe(false);
    expect(classes(fieldShellClass({ multiline: true, touch: true }))).toContain("min-h-control-touch");
    expect(classes(fieldShellClass({ open: true }))).toEqual(
      expect.arrayContaining(["outline-2", "outline-border-focused"]),
    );
  });

  it("lets the inline field take caption text and a width of the caller's", () => {
    expect(classes(inputClass({ inline: true }))).toEqual(expect.arrayContaining(["w-full", "type-body"]));
    const small = classes(inputClass({ inline: true, compact: true, fit: true, extra: "w-36" }));
    expect(small).toEqual(expect.arrayContaining(["type-caption", "w-36"]));
    expect(small).not.toContain("w-full");
    expect(small).not.toContain("type-body");
  });

  it("keeps a tall menu row a row, as tall as its lines", () => {
    const row = classes(menuRowClass({ tall: true }));
    expect(row).toEqual(expect.arrayContaining(["min-h-control-row", "items-center", "py-1.5", "gap-2"]));
    expect(row).not.toContain("h-control-row");
    expect(row).not.toContain("flex-col");
  });

  it("makes a count a pill that is round at one digit", () => {
    expect(classes(countPillClass())).toEqual(
      expect.arrayContaining(["rounded-full", "h-4.5", "min-w-4.5", "bg-surface-neutral"]),
    );
    expect(classes(countPillClass({ tone: "primary", size: "md", extra: "ml-1" }))).toEqual(
      expect.arrayContaining(["h-6", "min-w-6", "bg-surface-primary-bold", "text-content-on-primary", "ml-1"]),
    );
  });

  it("holds the working dot still for reduced motion", () => {
    expect(classes(activityDotClass())).toContain("motion-reduce:animate-none");
  });

  it("exports the tooltip's skin without its place on the page", () => {
    const skin = classes(TOOLTIP_CLASS);
    expect(skin).toEqual(expect.arrayContaining(["bg-surface-inverse", "text-content-inverse", "rounded-md"]));
    expect(skin).not.toContain("hidden");
    expect(skin).not.toContain("fixed");
  });

  it("keeps a tooltip's skin on one line when asked, with no width to wrap at", () => {
    const wrapped = classes(TOOLTIP_CLASS);
    expect(wrapped).toEqual(expect.arrayContaining(["whitespace-normal", "max-w-[480px]"]));
    const oneLine = classes(tooltipClass("nowrap"));
    expect(oneLine).toEqual(expect.arrayContaining(["whitespace-nowrap", "bg-surface-inverse", "rounded-md"]));
    expect(oneLine).not.toContain("whitespace-normal");
    expect(oneLine).not.toContain("max-w-[480px]");
  });

  it("sizes a button for touch only inside a touch layout when asked to", () => {
    const auto = classes(buttonClass("ghost", { icon: true, sm: true, touch: "auto" }));
    expect(auto).toEqual(expect.arrayContaining(["size-control-sm", "in-data-touch:size-control-touch"]));
    expect(auto).not.toContain("size-control-touch");
    const text = classes(buttonClass("secondary", { touch: "auto" }));
    expect(text).toEqual(expect.arrayContaining(["h-control-md", "in-data-touch:h-control-touch"]));
    expect(classes(buttonClass("ghost", { icon: true, touch: true }))).toContain("size-control-touch");
  });

  it("keeps the side tightened for an icon when the touch size comes from the layout", () => {
    const start = classes(buttonClass("secondary", { touch: "auto", iconStart: true }));
    expect(start).toEqual(expect.arrayContaining(["in-data-touch:pl-2.5", "in-data-touch:pr-3.5"]));
    const plain = classes(buttonClass("secondary", { touch: "auto" }));
    expect(plain).toEqual(expect.arrayContaining(["in-data-touch:pl-3.5", "in-data-touch:pr-3.5"]));
  });

  it("leaves the hover and pressed states out of a readonly recipe", () => {
    for (const variant of ["secondary", "ghost", "quiet"] as const) {
      const readonly = classes(buttonClass(variant, { readonly: true }));
      expect(readonly.filter((utility) => utility.includes("hover:") || utility.includes("active:"))).toEqual([]);
      const live = classes(buttonClass(variant));
      expect(live.some((utility) => utility.includes("hover:"))).toBe(true);
    }
  });

  it("turns a ghost's glyph danger under the pointer, in place of its own hover colour", () => {
    const bin = classes(buttonClass("ghost", { icon: true, xs: true, hoverTone: "danger" }));
    expect(bin).toContain("not-disabled:not-aria-disabled:hover:text-content-danger");
    expect(bin).not.toContain("not-disabled:not-aria-disabled:hover:text-content");
    expect(classes(buttonClass("secondary", { hoverTone: "danger" }))).not.toContain(
      "not-disabled:not-aria-disabled:hover:text-content-danger",
    );
  });
});
