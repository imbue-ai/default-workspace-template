import { describe, expect, it } from "vitest";
import { ContentHeightReporter } from "./contentHeight";

function reporter(): { reporter: ContentHeightReporter; said: [number, number][] } {
  const said: [number, number][] = [];
  return { reporter: new ContentHeightReporter((height, width) => said.push([height, width])), said };
}

describe("the page's word on its content's height", () => {
  it("waits for the shell's greeting, then says the height, rounded up, with its width, and each change after", () => {
    const { reporter: sizes, said } = reporter();

    sizes.noteSize(150.2, 240);
    expect(said).toEqual([]);
    sizes.noteGreeted();
    sizes.noteSize(151, 240);
    sizes.noteSize(180, 240);

    expect(said).toEqual([
      [151, 240],
      [180, 240],
    ]);
  });

  it("says a new width at the same height, so the shell knows the height it has holds at that width", () => {
    const { reporter: sizes, said } = reporter();
    sizes.noteGreeted();

    sizes.noteSize(150, 240);
    sizes.noteSize(150, 210.5);

    expect(said).toEqual([
      [150, 240],
      [150, 210.5],
    ]);
  });

  it("never says the same size twice in a row, nor a size that is not positive", () => {
    const { reporter: sizes, said } = reporter();
    sizes.noteGreeted();

    sizes.noteSize(0, 240);
    sizes.noteSize(120, 0);
    sizes.noteSize(120, 240);
    sizes.noteSize(119.5, 240);

    expect(said).toEqual([[120, 240]]);
  });

  it("says it again to a shell that greets the page again", () => {
    const { reporter: sizes, said } = reporter();
    sizes.noteGreeted();
    sizes.noteSize(120, 240);

    sizes.noteGreeted();

    expect(said).toEqual([
      [120, 240],
      [120, 240],
    ]);
  });
});
