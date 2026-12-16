import { beforeEach, describe, expect, it } from "vitest";
import type { DictationProblem } from "@imbue/workspace-voice/src/dictation";
import {
  MICROPHONE_ASKED_OF_CHROME,
  dictationProblemToTell,
  noteMicrophoneGrantedOnRequest,
} from "./microphoneRequest";

const FRAME_BLOCKED: DictationProblem = {
  kind: "frame_blocked",
  message: "This page hasn't been given the microphone by the window around it, so it can't listen here.",
  canRetry: false,
};
const BLOCKED: DictationProblem = { kind: "blocked", message: "The microphone is blocked.", canRetry: false };
const MISSING: DictationProblem = { kind: "missing", message: "No microphone was found.", canRetry: true };

beforeEach(() => {
  noteMicrophoneGrantedOnRequest(false);
});

describe("what a dictation tells of a microphone its frame was not given", () => {
  it("says the question is Imbue Studio's under a chrome that held it back, however the browser named the refusal", () => {
    noteMicrophoneGrantedOnRequest(true);

    expect(dictationProblemToTell(FRAME_BLOCKED)).toBe(MICROPHONE_ASKED_OF_CHROME);
    expect(dictationProblemToTell(BLOCKED)).toBe(MICROPHONE_ASKED_OF_CHROME);
    expect(MICROPHONE_ASKED_OF_CHROME.message).toContain("Imbue Studio");
    expect(MICROPHONE_ASKED_OF_CHROME.canRetry).toBe(false);
  });

  it("keeps the browser's own notice under a chrome that never said it held the microphone back", () => {
    expect(dictationProblemToTell(FRAME_BLOCKED)).toBe(FRAME_BLOCKED);
    expect(dictationProblemToTell(BLOCKED)).toBe(BLOCKED);
  });

  it("tells any other problem as it is", () => {
    noteMicrophoneGrantedOnRequest(true);

    expect(dictationProblemToTell(MISSING)).toBe(MISSING);
    expect(dictationProblemToTell(null)).toBeNull();
  });
});
