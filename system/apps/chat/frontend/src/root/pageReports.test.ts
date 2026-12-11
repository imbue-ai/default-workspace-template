import { describe, expect, it } from "vitest";

import { makePageReports } from "./pageReports";

function reports(): { told: boolean[] } & ReturnType<typeof makePageReports<string>> {
  const told: boolean[] = [];
  return { told, ...makePageReports<string>((isAnyYes) => told.push(isAnyYes)) };
}

describe("makePageReports", () => {
  it("says nothing while no page has said yes", () => {
    const { told, note, forget, isAnyYes } = reports();

    note("chat-a", false);
    forget("chat-b");

    expect(told).toEqual([]);
    expect(isAnyYes()).toBe(false);
  });

  it("says yes from one page's yes to its no, each change once", () => {
    const { told, note } = reports();

    note("chat-a", true);
    note("chat-a", true);
    note("chat-a", false);
    note("chat-a", false);

    expect(told).toEqual([true, false]);
  });

  it("keeps saying yes while another page still says it", () => {
    const { told, note, isAnyYes } = reports();

    note("chat-a", true);
    note("chat-b", true);
    note("chat-b", false);
    expect(told).toEqual([true]);
    expect(isAnyYes()).toBe(true);

    note("chat-a", false);
    expect(told).toEqual([true, false]);
  });

  it("drops a page's word with the page, and says no once that was the last yes", () => {
    const { told, note, forget } = reports();

    note("chat-a", true);
    note("chat-b", true);
    forget("chat-a");
    expect(told).toEqual([true]);

    forget("chat-b");
    expect(told).toEqual([true, false]);

    // A page that comes back starts from having said nothing.
    note("chat-b", true);
    expect(told).toEqual([true, false, true]);
  });
});
