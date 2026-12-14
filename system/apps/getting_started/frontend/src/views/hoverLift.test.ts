import { describe, expect, it } from "vitest";

import { HOVER_GLYPH_GROUP, HOVER_LIFT_GROUP, HOVER_LIFT_TRANSITION, HOVER_SHADOW_SELF } from "./hoverLift";

describe("the New Tab hover recipes", () => {
  it("transitions the property a scale utility actually sets", () => {
    // Naming ``transform`` here matches nothing, and the growth lands in one frame. That bug
    // shipped once; this is what stops it coming back.
    expect(HOVER_LIFT_TRANSITION).toContain("scale");
    expect(HOVER_LIFT_TRANSITION).not.toContain("transform");
    for (const recipe of [HOVER_LIFT_GROUP, HOVER_GLYPH_GROUP]) {
      expect(recipe).toMatch(/group-hover:scale-\d+/);
      expect(recipe).toContain(HOVER_LIFT_TRANSITION);
    }
  });

  it("times every recipe alike, at the gesture's duration", () => {
    expect(HOVER_LIFT_TRANSITION).toContain("duration-gesture");
    for (const recipe of [HOVER_LIFT_GROUP, HOVER_SHADOW_SELF, HOVER_GLYPH_GROUP]) {
      expect(recipe).toContain(HOVER_LIFT_TRANSITION);
    }
  });

  it("keeps the tile itself still, and lets only its glyph grow", () => {
    expect(HOVER_SHADOW_SELF).not.toMatch(/scale-\d/);
    expect(HOVER_GLYPH_GROUP).toContain("group-hover:scale-115");
    // Grown from the left edge, so the glyph stays lined up with the text under it.
    expect(HOVER_GLYPH_GROUP).toContain("origin-left");
  });

  it("gives a press its own state: the card settles, the tile takes the pressed fill", () => {
    expect(HOVER_LIFT_GROUP).toContain("group-active:scale-100");
    expect(HOVER_SHADOW_SELF).toContain("active:bg-neutral-pressed");
  });
});
