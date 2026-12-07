import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DictationProblem } from "@imbue/workspace-voice/src/dictation";

const embed = vi.hoisted(() => ({
  sent: [] as { type: string; payload?: Record<string, unknown> }[],
}));

vi.mock("@imbue/workspace-ui/src/embed", () => ({
  REQUEST_MICROPHONE: "minds:request-microphone",
  sendToEmbedder: (type: string, payload?: Record<string, unknown>) => embed.sent.push({ type, payload }),
}));

import {
  MICROPHONE_ASKED_OF_CHROME,
  noteMicrophoneGrantedOnRequest,
  problemAfterAskingChrome,
} from "./microphoneRequest";

const FRAME_BLOCKED: DictationProblem = {
  kind: "frame_blocked",
  message: "This page hasn't been given the microphone by the window around it, so it can't listen here.",
  canRetry: false,
};
const BLOCKED: DictationProblem = { kind: "blocked", message: "The microphone is blocked.", canRetry: false };

beforeEach(() => {
  embed.sent.length = 0;
  noteMicrophoneGrantedOnRequest(false);
});

describe("asking the chrome for the microphone its frame was not given", () => {
  it("asks a chrome that grants it on request, and says the question is Imbue Studio's to answer", () => {
    noteMicrophoneGrantedOnRequest(true);

    expect(problemAfterAskingChrome(FRAME_BLOCKED)).toBe(MICROPHONE_ASKED_OF_CHROME);
    expect(embed.sent).toEqual([{ type: "minds:request-microphone", payload: undefined }]);
    expect(MICROPHONE_ASKED_OF_CHROME.message).toContain("Imbue Studio");
    expect(MICROPHONE_ASKED_OF_CHROME.canRetry).toBe(false);
  });

  it("asks nothing of a chrome that never said it grants it, and keeps the frame's own notice", () => {
    expect(problemAfterAskingChrome(FRAME_BLOCKED)).toBe(FRAME_BLOCKED);
    expect(embed.sent).toEqual([]);
  });

  it("asks nothing for a microphone the frame has, however else it failed", () => {
    noteMicrophoneGrantedOnRequest(true);

    expect(problemAfterAskingChrome(BLOCKED)).toBe(BLOCKED);
    expect(problemAfterAskingChrome(null)).toBeNull();
    expect(embed.sent).toEqual([]);
  });
});
