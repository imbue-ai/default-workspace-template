import { describe, expect, it } from "vitest";

import { whenText } from "./when";

// A fixed "now" in the test's own time zone, so the day boundaries are the ones the page would use.
const NOW = new Date(2026, 2, 10, 15, 0);

describe("whenText", () => {
  it("says today and yesterday in words, with the time", () => {
    expect(whenText(new Date(2026, 2, 10, 9, 5).toISOString(), NOW, "en-US")).toBe("Today at 9:05 AM");
    expect(whenText(new Date(2026, 2, 9, 21, 30).toISOString(), NOW, "en-US")).toBe("Yesterday at 9:30 PM");
  });

  it("starts with a small letter inside a sentence, and leaves the time and the date as they are", () => {
    expect(whenText(new Date(2026, 2, 10, 9, 5).toISOString(), NOW, "en-US", true)).toBe("today at 9:05 AM");
    expect(whenText(new Date(2026, 2, 9, 21, 30).toISOString(), NOW, "en-US", true)).toBe("yesterday at 9:30 PM");
    expect(whenText(new Date(2026, 0, 2, 8, 0).toISOString(), NOW, "en-US", true)).toBe("Jan 2, 2026 at 8:00 AM");
  });

  it("gives an older moment its date", () => {
    expect(whenText(new Date(2026, 0, 2, 8, 0).toISOString(), NOW, "en-US")).toBe("Jan 2, 2026 at 8:00 AM");
  });
});
