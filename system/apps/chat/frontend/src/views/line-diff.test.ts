import { describe, expect, it } from "vitest";
import { lineDiff } from "./line-diff";

describe("lineDiff", () => {
  // A one-line edit to a long note would otherwise show every line of it.
  it("folds the unchanged lines more than one away from a change into a count", () => {
    const before = ["# Tea", "", "Likes green tea.", "Brews it at 80C.", "Takes no sugar.", "Drinks it at 4pm."].join(
      "\n",
    );
    const after = ["# Tea", "", "Likes green tea.", "Brews it at 75C.", "Takes no sugar.", "Drinks it at 4pm."].join(
      "\n",
    );

    expect(lineDiff(before, after)).toEqual([
      ["fold", "2 unchanged lines"],
      ["same", "Likes green tea."],
      ["removed", "Brews it at 80C."],
      ["added", "Brews it at 75C."],
      ["same", "Takes no sugar."],
      ["fold", "1 unchanged line"],
    ]);
  });

  it("shows every line of a new note as added", () => {
    expect(lineDiff(null, "# Tea\nLikes green tea.")).toEqual([
      ["added", "# Tea"],
      ["added", "Likes green tea."],
    ]);
  });

  it("shows every line of a deleted note as removed", () => {
    expect(lineDiff("# Tea\nLikes green tea.", null)).toEqual([
      ["removed", "# Tea"],
      ["removed", "Likes green tea."],
    ]);
  });

  it("keeps a line that moved past another as one removed and one added line, not as two changes", () => {
    expect(lineDiff("a\nb\nc", "a\nc\nb")).toEqual([
      ["same", "a"],
      ["removed", "b"],
      ["same", "c"],
      ["added", "b"],
    ]);
  });

  it("folds a text with no change into one count", () => {
    expect(lineDiff("a\nb\nc", "a\nb\nc")).toEqual([["fold", "3 unchanged lines"]]);
  });

  it("shows nothing when there is no text either side", () => {
    expect(lineDiff(null, null)).toEqual([]);
  });
});
