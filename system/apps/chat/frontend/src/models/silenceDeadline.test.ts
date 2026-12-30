import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SilenceDeadline } from "./silenceDeadline";

describe("SilenceDeadline", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("fires once when nothing was heard in time", () => {
    const onSilent = vi.fn();
    new SilenceDeadline(onSilent).expectWithin(1000);

    vi.advanceTimersByTime(999);
    expect(onSilent).not.toHaveBeenCalled();
    vi.advanceTimersByTime(5000);
    expect(onSilent).toHaveBeenCalledOnce();
  });

  it("counts again from each word heard, and not at all once cleared", () => {
    const onSilent = vi.fn();
    const deadline = new SilenceDeadline(onSilent);
    deadline.expectWithin(1000);
    vi.advanceTimersByTime(900);
    deadline.expectWithin(1000);
    vi.advanceTimersByTime(900);
    deadline.clear();
    vi.advanceTimersByTime(5000);

    expect(onSilent).not.toHaveBeenCalled();
  });

  it("fires when asked after a sleep its timer stood still through", () => {
    const onSilent = vi.fn();
    const deadline = new SilenceDeadline(onSilent);
    deadline.expectWithin(1000);

    deadline.checkNow();
    expect(onSilent).not.toHaveBeenCalled();
    // The clock moves on; the timers do not.
    vi.setSystemTime(Date.now() + 60_000);
    deadline.checkNow();
    expect(onSilent).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(5000);

    expect(onSilent).toHaveBeenCalledOnce();
  });
});
