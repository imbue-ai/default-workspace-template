/**
 * A code to scan for a link, on the tour's cards: the link that opens the workspace on a phone, and the links out to
 * the community. Dark on a light tile whatever the workspace wears, since that is what a phone's camera reads, with
 * the tile's padding as the code's quiet zone (the stylesheet's ``.tour-qr``).
 */

import m from "mithril";
import qrcode from "qrcode-generator";

/** The code's side, in px, and the tile's whole width: the code (24 units of spacing) with the tile's padding (2.5 a
 *  side) and its edge (a quarter a side). What stands under a code (a link's button) is as wide. */
const QR_SIZE_PX = 96;
export const TOUR_QR_TILE_WIDTH_CLASS = "w-29.5";

interface QrDrawing {
  /** How many modules the code is across. */
  readonly count: number;
  /** Every dark module as a unit square, as one path. */
  readonly path: string;
}

/** Each link's drawing, kept: the card is redrawn several times a second while it follows what it points at. */
const DRAWINGS = new Map<string, QrDrawing>();

/** The drawing of the code for ``text``, at the middle level of error correction. */
export function qrDrawing(text: string): QrDrawing {
  const known = DRAWINGS.get(text);
  if (known !== undefined) return known;
  const code = qrcode(0, "M");
  code.addData(text);
  code.make();
  const count = code.getModuleCount();
  let path = "";
  for (let row = 0; row < count; row += 1) {
    for (let column = 0; column < count; column += 1) {
      if (code.isDark(row, column)) path += `M${column} ${row}h1v1h-1z`;
    }
  }
  const drawing = { count, path };
  DRAWINGS.set(text, drawing);
  return drawing;
}

/** The code for ``text`` on its tile, named ``label`` for someone who cannot see it. */
export function tourQr(text: string, label: string): m.Children {
  const { count, path } = qrDrawing(text);
  return m(
    "div",
    { "data-tour-qr": text, class: "tour-qr inline-flex shrink-0 rounded-lg border border-border-strong p-2.5" },
    m(
      "svg",
      {
        width: QR_SIZE_PX,
        height: QR_SIZE_PX,
        viewBox: `0 0 ${count} ${count}`,
        role: "img",
        "aria-label": label,
        "shape-rendering": "crispEdges",
      },
      m("path", { d: path }),
    ),
  );
}
