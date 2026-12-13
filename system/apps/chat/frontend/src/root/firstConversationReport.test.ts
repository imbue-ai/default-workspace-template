import { describe, expect, it } from "vitest";

import { makeFirstConversationReport } from "./firstConversationReport";
import type { FirstConversationStep } from "./firstConversationReport";

const PENDING: FirstConversationStep = { isPending: true, isTourAsked: false };
const OVER: FirstConversationStep = { isPending: false, isTourAsked: false };
const OVER_ASKING_FOR_THE_TOUR: FirstConversationStep = { isPending: false, isTourAsked: true };

function report(): { told: FirstConversationStep[] } & ReturnType<typeof makeFirstConversationReport> {
  const told: FirstConversationStep[] = [];
  return { told, ...makeFirstConversationReport((step) => told.push(step)) };
}

describe("makeFirstConversationReport", () => {
  it("says nothing until a chat list has arrived, then says what it said", () => {
    const { told, note } = report();

    note(null);
    expect(told).toEqual([]);

    note(OVER);
    expect(told).toEqual([OVER]);
  });

  it("tells a first conversation that is following its tree, and tells its end once", () => {
    const { told, note } = report();

    note(PENDING);
    note({ ...PENDING });
    note(OVER);
    note({ ...OVER });

    expect(told).toEqual([PENDING, OVER]);
  });

  it("tells an end that asked for the tour, which differs from one that did not", () => {
    const { told, note } = report();

    note(PENDING);
    note(OVER_ASKING_FOR_THE_TOUR);
    note({ ...OVER_ASKING_FOR_THE_TOUR });

    expect(told).toEqual([PENDING, OVER_ASKING_FOR_THE_TOUR]);
  });

  it("tells a shell that greets the root what it was told before, since that shell has heard nothing", () => {
    const { told, note, forgetTold } = report();

    note(PENDING);
    forgetTold();
    note(PENDING);
    expect(told).toEqual([PENDING, PENDING]);

    note(OVER);
    forgetTold();
    note(OVER);
    expect(told).toEqual([PENDING, PENDING, OVER, OVER]);
  });

  it("keeps a greeting that comes before any chat list for the list's arrival", () => {
    const { told, note, forgetTold } = report();

    forgetTold();
    note(null);
    note(PENDING);

    expect(told).toEqual([PENDING]);
  });
});
