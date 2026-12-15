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
    const copy = describeFailure(usageLimit(resetsAt), "Anthropic", NOW, false, false);
    const time = resetsAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(copy.title).toBe("Anthropic usage limit reached");
    expect(copy.detail).toBe(`This account has used up its plan for now. It resets at ${time}.`);
  });

  it("gives the date of a reset on another day", () => {
    const resetsAt = new Date(2026, 11, 14, 9, 0);
    const date = resetsAt.toLocaleDateString([], { month: "short", day: "numeric" });
    expect(describeFailure(usageLimit(resetsAt), null, NOW, false, false).detail).toContain(
      `It resets on ${date} at `,
    );
  });

  it("names no reset it was not told, nor one already past", () => {
    const base = "This account has used up its plan for now.";
    expect(describeFailure(usageLimit(null), null, NOW, false, false).detail).toBe(base);
    expect(describeFailure(usageLimit(new Date(2026, 11, 10, 14, 0)), null, NOW, false, false).detail).toBe(base);
  });

  it("says when the message will be sent again while a retry is armed", () => {
    const resetsAt = new Date(2026, 11, 10, 19, 30);
    const time = resetsAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(describeFailure(usageLimit(resetsAt), null, NOW, true, false).detail).toBe(
      `This account has used up its plan for now. Your message will be sent again when it resets at ${time}.`,
    );
  });

  it("leads a refused request with the provider's own message for it, when the failure carried one", () => {
    const refused = (message: string | null): AssistantMessageEvent => ({
      ...(assistantMessageFixture("err-1", "API Error: 400") as AssistantMessageEvent),
      is_api_error: true,
      api_error_kind: "invalid_request",
      api_error_message: message,
    });

    expect(describeFailure(refused("max_tokens: too large"), null, NOW, false, false).detail).toBe(
      "The provider said: max_tokens: too large.",
    );
    expect(describeFailure(refused(null), null, NOW, false, false).detail).toBe(
      "The provider's message below says what went wrong.",
    );
  });
});
