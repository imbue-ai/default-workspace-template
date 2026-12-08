import { describe, expect, it } from "vitest";
import { ContentHeightReporter } from "./contentHeight";

function reporter(): { reporter: ContentHeightReporter; said: number[] } {
  const said: number[] = [];
  return { reporter: new ContentHeightReporter((height) => said.push(height)), said };
}

describe("the page's word on its content's height", () => {
  it("waits for the shell's greeting, then says the height, rounded up, and each change after", () => {
    const { reporter: heights, said } = reporter();

    heights.noteHeight(150.2);
    expect(said).toEqual([]);
    heights.noteGreeted();
    heights.noteHeight(151);
    heights.noteHeight(180);

    expect(said).toEqual([151, 180]);
  });

  it("never says the same height twice in a row, nor a height that is not positive", () => {
    const { reporter: heights, said } = reporter();
    heights.noteGreeted();

    heights.noteHeight(0);
    heights.noteHeight(120);
    heights.noteHeight(119.5);

    expect(said).toEqual([120]);
  });

  it("says it again to a shell that greets the page again", () => {
    const { reporter: heights, said } = reporter();
    heights.noteGreeted();
    heights.noteHeight(120);

    heights.noteGreeted();

    expect(said).toEqual([120, 120]);
  });
});
