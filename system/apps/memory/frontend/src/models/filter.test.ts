import { describe, expect, it } from "vitest";

import { rowOf } from "../testing/records";
import { kindLabel, matchingNotes } from "./filter";

const tea = rowOf({ note_id: "tea", title: "Tea", summary: "Likes green tea", kind: "user" });
const jazz = rowOf({ note_id: "jazz", title: "Jazz", summary: "Plays piano", kind: "user" });
const terse = rowOf({ note_id: "terse", title: "Be terse", summary: "No long answers over tea", kind: "feedback" });
const style = rowOf({ note_id: "style", title: "Code style", summary: "Short functions", kind: "feedback" });
const leaf = rowOf({ note_id: "leaf", title: "Leaf", summary: "Prefers loose leaf", kind: "preference" });
const notes = [tea, jazz, terse, style, leaf];

function ids(rows: readonly { note_id: string }[]): string[] {
  return rows.map((row) => row.note_id);
}

describe("matchingNotes", () => {
  it("matches the title or the summary whatever their case", () => {
    // "TEA" is in Tea's title and in Be terse's summary ("over tea"), and in no other.
    expect(ids(matchingNotes(notes, "TEA", null))).toEqual(["tea", "terse"]);
  });

  it("applies the type filter and the search together", () => {
    // Tea matches "tea" but is the user's; Code style is feedback but does not match.
    expect(ids(matchingNotes(notes, "tea", "feedback"))).toEqual(["terse"]);
  });

  it("finds a type it does not know under Other, and only there", () => {
    expect(ids(matchingNotes(notes, "", "other"))).toEqual(["leaf"]);
    expect(ids(matchingNotes(notes, "", "user"))).toEqual(["tea", "jazz"]);
  });

  it("keeps every memory with no search and no type", () => {
    expect(ids(matchingNotes(notes, "  ", null))).toEqual(["tea", "jazz", "terse", "style", "leaf"]);
  });
});

describe("kindLabel", () => {
  it("names the known types and shows any other as it is", () => {
    expect(["user", "feedback", "project", "reference", "preference"].map(kindLabel)).toEqual([
      "You",
      "Feedback",
      "Projects",
      "References",
      "preference",
    ]);
  });
});
