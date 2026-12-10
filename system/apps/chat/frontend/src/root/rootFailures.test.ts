// @vitest-environment jsdom
/**
 * How a message from outside a chat that the chat would not take is told.
 */
import { describe, expect, it } from "vitest";
import { readFailure } from "@imbue/workspace-ui/src/models/failure";
import { HttpError } from "@imbue/workspace-ui/src/models/http";

function httpError(status: number, body: unknown): HttpError {
  return new HttpError(readFailure({ status, body, rawText: JSON.stringify(body), requestKind: "change" }));
}

describe("a message from outside a chat that the chat would not take", () => {
  it("says the message is in the chat's box when it was refused, with the refusal behind See details", async () => {
    const { describeIntakeApplyFailure } = await import("./rootFailures");
    const refused = httpError(400, { detail: "A pick names one of the chats that can take a message" });
    const lines = describeIntakeApplyFailure(refused, { kind: "here" });
    expect(lines.body).toEqual(["Your message couldn't be sent to this chat. It's in the box below.", null]);
    expect(lines.details).toContain("A pick names one of the chats");
    expect(lines.isHelpOwed).toBe(false);
  });

  it("owes help for a refusal the chat app wrote a sentence about, unless it called the refusal routine", async () => {
    const { describeIntakeApplyFailure } = await import("./rootFailures");
    const failed = httpError(500, {
      detail: "mngr failed",
      user_facing_message: "Chat couldn't take this. Try again.",
    });
    expect(describeIntakeApplyFailure(failed, { kind: "here" }).isHelpOwed).toBe(true);
    const gone = httpError(404, {
      detail: "Chat 'agent-1' not found",
      user_facing_message: "That chat is no longer here. Pick another chat, or start a new one.",
      kind: "chat_gone",
      routine: true,
    });
    expect(describeIntakeApplyFailure(gone, { kind: "none" }).isHelpOwed).toBe(false);
  });

  it("does not claim where the message went when nothing answered", async () => {
    const { describeIntakeApplyFailure } = await import("./rootFailures");
    const unanswered = httpError(504, null);
    expect(describeIntakeApplyFailure(unanswered, { kind: "none" }).body).toEqual([
      "The workspace didn't answer. Your message may not have reached its chat.",
    ]);
  });
});
