import { describe, expect, it } from "vitest";
import { bannerClass } from "./notice";

describe("bannerClass", () => {
  it("puts neutral-bold on the inverse surface", () => {
    const classes = bannerClass("banner", "neutral-bold").split(" ");
    expect(classes).toContain("bg-surface-inverse");
    expect(classes).toContain("text-content-inverse");
    expect(classes).not.toContain("shadow-overlay");
  });

  it("lifts a floating banner onto the overlay shadow, whatever its tone", () => {
    expect(bannerClass("toast", "neutral-bold", { floating: true }).split(" ")).toContain("shadow-overlay");
    // A toast also stands off a dark surface under it, where its shadow does not show, on a hairline edge.
    expect(bannerClass("toast", "neutral-bold", { floating: true }).split(" ")).toEqual(
      expect.arrayContaining(["ring-1", "ring-content-inverse-subtle"]),
    );
    expect(bannerClass("banner", "neutral-bold").split(" ")).not.toContain("ring-1");
    expect(bannerClass("banner", "danger", { floating: true }).split(" ")).toContain("shadow-overlay");
    expect(bannerClass("banner", "danger").split(" ")).not.toContain("shadow-overlay");
  });
});
