import { describe, expect, it } from "vitest";
import type { AssistantMessageEvent } from "../models/Response";
import { USAGE_LIMIT_KIND } from "../models/Response";
import { assistantMessageFixture } from "../models/transcriptEventFixture";
import { describeFailure } from "./provider-error-card";

describe("describeFailure", () => {
  const NOW = new Date(2026, 11, 10, 15, 0);

  function usageLimit(resetsAt: Date | null): AssistantMessageEvent {
    return {
      ...(assistantMessageFixture("err-1", "You've hit your 5-hour limit") as AssistantMessageEvent),
      is_api_error: true,
      api_error_kind: USAGE_LIMIT_KIND,
      ...(resetsAt === null ? {} : { limit_resets_at: resetsAt.toISOString() }),
    };
  }

  it("names the provider and says when the limit resets, on the user's clock", () => {
    const resetsAt = new Date(2026, 11, 10, 19, 30);
    const copy = describeFailure(usageLimit(resetsAt), "Anthropic", NOW);
    const time = resetsAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(copy.title).toBe("Anthropic usage limit reached");
    expect(copy.detail).toBe(`This account has used up its plan for now. It resets at ${time}.`);
  });

  it("gives the date of a reset on another day", () => {
    const resetsAt = new Date(2026, 11, 14, 9, 0);
    const date = resetsAt.toLocaleDateString([], { month: "short", day: "numeric" });
    expect(describeFailure(usageLimit(resetsAt), null, NOW).detail).toContain(`It resets on ${date} at `);
  });

  it("says a limit that has already lifted has reset, and says nothing of a reset it was not told", () => {
    expect(describeFailure(usageLimit(new Date(2026, 11, 10, 14, 0)), null, NOW).detail).toContain(
      "It has reset since.",
    );
    expect(describeFailure(usageLimit(null), null, NOW).detail).toBe("This account has used up its plan for now.");
  });
});
