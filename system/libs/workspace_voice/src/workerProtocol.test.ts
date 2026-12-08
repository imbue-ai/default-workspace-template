import { describe, expect, it } from "vitest";
import { ENGINE_PROTOCOL_VERSION } from "./workerProtocol";

describe("the engine protocol", () => {
  it("is version 1", () => {
    expect(ENGINE_PROTOCOL_VERSION).toBe(1);
  });
});
