/** The gate the phone bar's Send waits at: open at once while input flows, answered when it starts to, closed after
 *  the bound. */
import { describe, expect, it } from "vitest";

import { InputReadiness } from "./input_readiness";
import { FakeScheduler } from "./testing/fakeScheduler";

function build(): { readiness: InputReadiness; clock: FakeScheduler } {
  const clock = new FakeScheduler();
  return { readiness: new InputReadiness(clock, 5000), clock };
}

describe("InputReadiness", () => {
  it("answers at once while input may flow, arming nothing", async () => {
    const { readiness, clock } = build();
    readiness.set(true);
    expect(readiness.isInputReady).toBe(true);
    expect(await readiness.untilReady()).toBe(true);
    expect(clock.pendingCount).toBe(0);
  });

  it("answers everyone waiting the moment input may flow, and disarms their bounds", async () => {
    const { readiness, clock } = build();
    const first = readiness.untilReady();
    const second = readiness.untilReady();
    expect(clock.pendingCount).toBe(2);
    clock.advance(4999);
    readiness.set(true);
    expect(await first).toBe(true);
    expect(await second).toBe(true);
    expect(clock.pendingCount).toBe(0);
  });

  it("gives up after the bound, and a later yes answers nobody twice", async () => {
    const { readiness, clock } = build();
    const waited = readiness.untilReady();
    clock.advance(5000);
    expect(await waited).toBe(false);
    readiness.set(true);
    expect(clock.pendingCount).toBe(0);
  });

  it("a no while waiting changes nothing until the bound or a yes", async () => {
    const { readiness, clock } = build();
    const waited = readiness.untilReady();
    readiness.set(false);
    clock.advance(100);
    readiness.set(true);
    expect(await waited).toBe(true);
  });
});
