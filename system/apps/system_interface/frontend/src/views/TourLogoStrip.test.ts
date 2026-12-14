import { describe, expect, it } from "vitest";
import { TOUR_LOGO_SERVICE_COUNT, TOUR_LOGO_URLS } from "./TourLogoStrip";

describe("the tour's service logos", () => {
  it("finds the artwork of every service the row names", () => {
    // Fewer means Imbue Studio's icon set renamed or dropped one, which would otherwise show only as a shorter row.
    expect(TOUR_LOGO_URLS).toHaveLength(TOUR_LOGO_SERVICE_COUNT);
    expect(new Set(TOUR_LOGO_URLS).size).toBe(TOUR_LOGO_SERVICE_COUNT);
    for (const url of TOUR_LOGO_URLS) expect(url).toMatch(/\.svg/);
  });
});
