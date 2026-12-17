/**
 * A line-by-line comparison of a memory's text before and after a change, as its card shows it.
 */

/** A line as the comparison shows it: kept, gone, new, or a count standing for a run of unchanged lines. */
export type DiffLineKind = "same" | "removed" | "added" | "fold";

function linesOf(text: string | null): string[] {
  return text === null ? [] : text.split("\n");
}

/** Every line of both texts, in order, by the longest run of lines the two share. */
function fullDiff(beforeLines: readonly string[], afterLines: readonly string[]): [DiffLineKind, string][] {
  // commonLength[i][j]: the longest common subsequence of beforeLines[i:] and afterLines[j:].
  const commonLength: number[][] = Array.from({ length: beforeLines.length + 1 }, () =>
    new Array<number>(afterLines.length + 1).fill(0),
  );
  for (let i = beforeLines.length - 1; i >= 0; i--) {
    for (let j = afterLines.length - 1; j >= 0; j--) {
      commonLength[i][j] =
        beforeLines[i] === afterLines[j]
          ? commonLength[i + 1][j + 1] + 1
          : Math.max(commonLength[i + 1][j], commonLength[i][j + 1]);
    }
  }
  const lines: [DiffLineKind, string][] = [];
  let i = 0;
  let j = 0;
  while (i < beforeLines.length && j < afterLines.length) {
    if (beforeLines[i] === afterLines[j]) {
      lines.push(["same", beforeLines[i]]);
      i++;
      j++;
    } else if (commonLength[i + 1][j] >= commonLength[i][j + 1]) {
      lines.push(["removed", beforeLines[i++]]);
    } else {
      lines.push(["added", afterLines[j++]]);
    }
  }
  while (i < beforeLines.length) lines.push(["removed", beforeLines[i++]]);
  while (j < afterLines.length) lines.push(["added", afterLines[j++]]);
  return lines;
}

/** The comparison of two texts (null: absent). Unchanged lines more than one away from a change fold into a count,
 *  so a one-line edit to a long note shows as that line and its neighbours. */
export function lineDiff(before: string | null, after: string | null): [DiffLineKind, string][] {
  const lines = fullDiff(linesOf(before), linesOf(after));
  const isNearChange = (position: number): boolean =>
    [position - 1, position, position + 1].some(
      (neighbour) => lines[neighbour] !== undefined && lines[neighbour][0] !== "same",
    );
  const shown: [DiffLineKind, string][] = [];
  let foldedCount = 0;
  const flushFolded = (): void => {
    if (foldedCount > 0) shown.push(["fold", `${foldedCount} unchanged line${foldedCount === 1 ? "" : "s"}`]);
    foldedCount = 0;
  };
  lines.forEach((line, position) => {
    if (line[0] === "same" && !isNearChange(position)) {
      foldedCount++;
      return;
    }
    flushFolded();
    shown.push(line);
  });
  flushFolded();
  return shown;
}
