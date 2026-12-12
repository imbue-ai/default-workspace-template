import { describe, expect, it } from "vitest";

import { makePageReports } from "./pageReports";

function reports(): { said: boolean[] } & ReturnType<typeof makePageReports<string>> {
  const said: boolean[] = [];
  return { said, ...makePageReports<string>((isAnyYes) => said.push(isAnyYes)) };
}

describe("makePageReports", () => {
  it("says nothing until a page has said something", () => {
    const { said, forget, told } = reports();

    forget("chat-b");

    expect(said).toEqual([]);
    expect(told()).toBeNull();
  });

  it("says a page's first no, and nothing more for the same no", () => {
    const { said, note, forget, told } = reports();

    note("chat-a", false);
    note("chat-a", false);
    forget("chat-a");

    expect(said).toEqual([false]);
    expect(told()).toBe(false);
  });

  it("says yes from one page's yes to its no, each change once", () => {
    const { said, note } = reports();

    note("chat-a", true);
    note("chat-a", true);
    note("chat-a", false);
    note("chat-a", false);

    expect(said).toEqual([true, false]);
  });

  it("keeps saying yes while another page still says it", () => {
    const { said, note, told } = reports();

    note("chat-a", true);
    note("chat-b", true);
    note("chat-b", false);
    expect(said).toEqual([true]);
    expect(told()).toBe(true);

    note("chat-a", false);
    expect(said).toEqual([true, false]);
  });

  it("drops a page's word with the page, and says no once that was the last yes", () => {
    const { said, note, forget } = reports();

    note("chat-a", true);
    note("chat-b", true);
    forget("chat-a");
    expect(said).toEqual([true]);

    forget("chat-b");
    expect(said).toEqual([true, false]);

    // A page that comes back starts from having said nothing.
    note("chat-b", true);
    expect(said).toEqual([true, false, true]);
  });
});
