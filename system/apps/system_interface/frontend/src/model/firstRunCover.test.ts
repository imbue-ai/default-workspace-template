import { afterEach, describe, expect, it } from "vitest";

import {
  applyFirstRunProviderStep,
  firstRunProvidersUrl,
  isFirstRunProviderStepPending,
  noteChromeWashesExit,
  resetFirstRunCoverForTesting,
  setFirstRunProviderStep,
} from "./firstRunCover";
import type { FirstRunChrome } from "./firstRunCover";

/** A chrome that records what it hears and holds what it is asked to run later. */
function recordingChrome(): { chrome: FirstRunChrome; reports: boolean[]; scheduled: [() => void, number][] } {
  const reports: boolean[] = [];
  const scheduled: [() => void, number][] = [];
  return {
    chrome: {
      report: (isPending) => reports.push(isPending),
      coverMs: 560,
      schedule: (run, ms) => scheduled.push([run, ms]),
    },
    reports,
    scheduled,
  };
}

describe("the first run's cover", () => {
  afterEach(() => {
    resetFirstRunCoverForTesting();
  });

  it("frames the reporting app's own page while the step is owed, naming the client it is framed in, and nothing once it is not", () => {
    expect(isFirstRunProviderStepPending()).toBe(false);
    expect(firstRunProvidersUrl("client-1")).toBeNull();

    expect(setFirstRunProviderStep(true, "https://chat.example")).toBe(true);
    expect(isFirstRunProviderStepPending()).toBe(true);
    expect(firstRunProvidersUrl("client-1")).toBe("https://chat.example/?view=first-run&client_id=client-1");
    // Told the same thing again: nothing to redraw.
    expect(setFirstRunProviderStep(true, "https://chat.example")).toBe(false);

    expect(setFirstRunProviderStep(false, "https://chat.example")).toBe(true);
    expect(firstRunProvidersUrl("client-1")).toBeNull();
  });

  it("tells the chrome the page went up, and takes it down at once for a chrome that does not wash its end", () => {
    const { chrome, reports, scheduled } = recordingChrome();
    let redraws = 0;
    applyFirstRunProviderStep(true, "https://chat.example", chrome, () => redraws++);
    applyFirstRunProviderStep(true, "https://chat.example", chrome, () => redraws++);
    expect(reports).toEqual([true]);
    expect(redraws).toBe(1);

    applyFirstRunProviderStep(false, "https://chat.example", chrome, () => redraws++);
    expect(reports).toEqual([true, false]);
    expect(scheduled).toEqual([]);
    expect(isFirstRunProviderStepPending()).toBe(false);
    expect(redraws).toBe(2);
  });

  it("keeps the page up under a washing chrome's color for its cover time, then takes it down", () => {
    const { chrome, reports, scheduled } = recordingChrome();
    noteChromeWashesExit(true, chrome);
    let redraws = 0;
    applyFirstRunProviderStep(true, "https://chat.example", chrome, () => redraws++);
    applyFirstRunProviderStep(false, "https://chat.example", chrome, () => redraws++);
    // Said again while the color is coming: nothing more is reported or scheduled.
    applyFirstRunProviderStep(false, "https://chat.example", chrome, () => redraws++);
    expect(reports).toEqual([true, false]);
    expect(isFirstRunProviderStepPending()).toBe(true);
    expect(scheduled.map(([, ms]) => ms)).toEqual([560]);

    scheduled[0][0]();
    expect(isFirstRunProviderStepPending()).toBe(false);
    expect(redraws).toBe(2);
  });

  it("tells a chrome that starts listening late about a page already up, and reports no end for a page never up", () => {
    const { chrome, reports } = recordingChrome();
    applyFirstRunProviderStep(false, "https://chat.example", chrome, () => undefined);
    expect(reports).toEqual([]);

    setFirstRunProviderStep(true, "https://chat.example");
    noteChromeWashesExit(true, chrome);
    expect(reports).toEqual([true]);
  });

  it("does not tell the chrome the page is up again while it is coming down under the color", () => {
    const { chrome, reports, scheduled } = recordingChrome();
    noteChromeWashesExit(true, chrome);
    applyFirstRunProviderStep(true, "https://chat.example", chrome, () => undefined);
    applyFirstRunProviderStep(false, "https://chat.example", chrome, () => undefined);
    noteChromeWashesExit(true, chrome);
    expect(reports).toEqual([true, false]);
    scheduled[0][0]();
  });

  it.each([
    ["at once", false],
    ["under a washing chrome's color", true],
  ])(
    "stays down once the step has ended %s, though a window that read it before the end says it is owed",
    (_how, isWashed) => {
      const { chrome, reports, scheduled } = recordingChrome();
      noteChromeWashesExit(isWashed, chrome);
      let redraws = 0;
      applyFirstRunProviderStep(true, "https://chat.example", chrome, () => redraws++);
      applyFirstRunProviderStep(false, "https://chat.example", chrome, () => redraws++);
      for (const [run] of scheduled) run();

      applyFirstRunProviderStep(true, "https://chat.example", chrome, () => redraws++);

      expect(isFirstRunProviderStepPending()).toBe(false);
      expect(reports).toEqual([true, false]);
      expect(redraws).toBe(2);
    },
  );

  it("goes up for a step that comes to be owed after a window said it was not", () => {
    const { chrome, reports } = recordingChrome();
    applyFirstRunProviderStep(false, "https://chat.example", chrome, () => undefined);

    applyFirstRunProviderStep(true, "https://chat.example", chrome, () => undefined);

    expect(firstRunProvidersUrl("client-1")).toBe("https://chat.example/?view=first-run&client_id=client-1");
    expect(reports).toEqual([true]);
  });
});
