import { describe, expect, it } from "vitest";

import { failureSentence, failureText, notAnsweredSentence, readFailure, type RequestKind } from "./failure";

const CLOSE_FAILED = "This window couldn't be closed";

function answer(status: number, body: unknown, rawText: string | null = null, requestKind: RequestKind = "change") {
  return readFailure({ status, body, rawText, requestKind });
}

describe("failureSentence", () => {
  it("shows the server's sentence as written, owing help unless the server calls the refusal routine", () => {
    const told = failureSentence(
      answer(503, { detail: "x", user_facing_message: "Chat is still starting.", routine: true }),
      CLOSE_FAILED,
    );
    expect(told).toEqual({ message: "Chat is still starting.", details: "HTTP 503\nx", isHelpOwed: false });
    const broken = answer(500, { user_facing_message: "Docs couldn't read its notes." });
    expect(failureSentence(broken, CLOSE_FAILED).isHelpOwed).toBe(true);
    // Only the boolean true counts: any other value leaves help owed.
    const mistyped = answer(500, { user_facing_message: "Docs couldn't read its notes.", routine: "true" });
    expect(failureSentence(mistyped, CLOSE_FAILED).isHelpOwed).toBe(true);
  });

  it("keeps a reason that only repeats the server's sentence out of See details, which then says the status", () => {
    const sentence = "You signed out of the account this chat runs on. Choose a provider to continue it on.";
    const told = failureSentence(answer(409, { detail: sentence, user_facing_message: sentence }), CLOSE_FAILED);
    expect(told).toEqual({ message: sentence, details: "HTTP 409", isHelpOwed: true });
    expect(failureText(answer(409, { detail: sentence, user_facing_message: sentence }))).toBe(sentence);
  });

  it("says only that the workspace didn't answer, never prefixed with what failed, for a read and for a change", () => {
    expect(failureSentence(answer(0, null, "Failed to fetch"), CLOSE_FAILED)).toEqual({
      message: notAnsweredSentence("change"),
      details: "Failed to fetch",
      isHelpOwed: false,
    });
    expect(failureSentence(answer(502, null, "Bad Gateway", "read"), CLOSE_FAILED).message).toBe(
      notAnsweredSentence("read"),
    );
  });

  it("names what failed for a refusal with a reason, the reason behind See details and no help owed", () => {
    expect(failureSentence(answer(409, { detail: "Window win-1 is pinned" }), CLOSE_FAILED)).toEqual({
      message: "This window couldn't be closed.",
      details: "HTTP 409\nWindow win-1 is pinned",
      isHelpOwed: false,
    });
  });

  it("says to try again, and owes help, when the server failed with a reason or answered with none", () => {
    expect(failureSentence(answer(502, { detail: "buddy answered the launch with 500: boom" }), CLOSE_FAILED)).toEqual(
      {
        message: "This window couldn't be closed. Try again.",
        details: "HTTP 502\nbuddy answered the launch with 500: boom",
        isHelpOwed: true,
      },
    );
    expect(failureSentence(answer(500, null, "<html>oops</html>"), CLOSE_FAILED)).toEqual({
      message: "This window couldn't be closed. Try again.",
      details: "HTTP 500\n<html>oops</html>",
      isHelpOwed: true,
    });
  });

  it("leaves out trying again where a button beside the sentence retries it, or nothing can", () => {
    const crashed = answer(500, null, "<html>oops</html>");
    const explained = answer(502, { detail: "buddy answered the launch with 500: boom" });
    const unanswered = answer(502, null, "Bad Gateway", "read");
    for (const retry of ["button", "none"] as const) {
      expect(failureSentence(crashed, CLOSE_FAILED, { retry }).message).toBe("This window couldn't be closed.");
      expect(failureSentence(explained, CLOSE_FAILED, { retry }).message).toBe("This window couldn't be closed.");
      expect(failureSentence(unanswered, CLOSE_FAILED, { retry }).message).toBe("The workspace didn't answer.");
    }
    expect(failureSentence(unanswered, CLOSE_FAILED, { retry: "redo" }).message).toBe(
      "The workspace didn't answer. Try again in a moment.",
    );
    // A change nothing answered may have gone through, whatever retries it.
    expect(failureSentence(answer(0, null), CLOSE_FAILED, { retry: "button" }).message).toBe(
      notAnsweredSentence("change"),
    );
  });

  it("names the workspace when the surface names nothing of its own", () => {
    expect(failureSentence(answer(400, { detail: "bad path" })).message).toBe("The workspace couldn't do that.");
  });
});

describe("failureText", () => {
  it("keeps the server's own words for a screen not yet worded, and our sentence where it gave none", () => {
    expect(failureText(answer(403, { detail: "This is a preview of a proposed change." }))).toBe(
      "This is a preview of a proposed change.",
    );
    expect(failureText(answer(502, { detail: "x answered 500: boom", user_facing_message: "X broke." }))).toBe(
      "x answered 500: boom",
    );
    expect(failureText(answer(502, { user_facing_message: "X broke." }))).toBe("X broke.");
    expect(failureText(answer(0, null, "Failed to fetch"))).toBe(notAnsweredSentence("change"));
    expect(failureText(answer(500, null, "<html>oops</html>"))).toBe("The workspace couldn't do that. Try again.");
  });
});
