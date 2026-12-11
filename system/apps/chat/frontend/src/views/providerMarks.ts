/**
 * Brand marks for the provider chooser's rows.
 *
 * Raw SVG strings rather than components because the modal renders icons through
 * `m.trust`, exactly as `icons.ts` does -- these are the same kind of thing, kept
 * separate only because they are brands rather than UI glyphs.
 *
 * Keyed by lane id, so a lane with no mark simply has no entry and the row keeps its
 * reserved icon column (which is what holds every label on the same left edge).
 */

const ANTHROPIC = `<svg width="{S}" height="{S}" viewBox="0 0 100 100" fill="hsl(14.8, 63.1%, 59.6%)" aria-hidden="true"><path d="m19.6 66.5 19.7-11 .3-1-.3-.5h-1l-3.3-.2-11.2-.3L14 53l-9.5-.5-2.4-.5L0 49l.2-1.5 2-1.3 2.9.2 6.3.5 9.5.6 6.9.4L38 49.1h1.6l.2-.7-.5-.4-.4-.4L29 41l-10.6-7-5.6-4.1-3-2-1.5-2-.6-4.2 2.7-3 3.7.3.9.2 3.7 2.9 8 6.1L37 36l1.5 1.2.6-.4.1-.3-.7-1.1L33 25l-6-10.4-2.7-4.3-.7-2.6c-.3-1-.4-2-.4-3l3-4.2L28 0l4.2.6L33.8 2l2.6 6 4.1 9.3L47 29.9l2 3.8 1 3.4.3 1h.7v-.5l.5-7.2 1-8.7 1-11.2.3-3.2 1.6-3.8 3-2L61 2.6l2 2.9-.3 1.8-1.1 7.7L59 27.1l-1.5 8.2h.9l1-1.1 4.1-5.4 6.9-8.6 3-3.5L77 13l2.3-1.8h4.3l3.1 4.7-1.4 4.9-4.4 5.6-3.7 4.7-5.3 7.1-3.2 5.7.3.4h.7l12-2.6 6.4-1.1 7.6-1.3 3.5 1.6.4 1.6-1.4 3.4-8.2 2-9.6 2-14.3 3.3-.2.1.2.3 6.4.6 2.8.2h6.8l12.6 1 3.3 2 1.9 2.7-.3 2-5.1 2.6-6.8-1.6-16-3.8-5.4-1.3h-.8v.4l4.6 4.5 8.3 7.5L89 80.1l.5 2.4-1.3 2-1.4-.2-9.2-7-3.6-3-8-6.8h-.5v.7l1.8 2.7 9.8 14.7.5 4.5-.7 1.4-2.6 1-2.7-.6-5.8-8-6-9-4.7-8.2-.5.4-2.9 30.2-1.3 1.5-3 1.2-2.5-2-1.4-3 1.4-6.2 1.6-8 1.3-6.4 1.2-7.9.7-2.6v-.2H49L43 72l-9 12.3-7.2 7.6-1.7.7-3-1.5.3-2.8L24 86l10-12.8 6-7.9 4-4.6-.1-.5h-.3L17.2 77.4l-4.7.6-2-2 .2-3 1-1 8-5.5Z"/></svg>`;

const OPENAI = `<svg width="{S}" height="{S}" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M22.2819 9.8211a5.9847 5.9847 0 0 0-.5157-4.9108 6.0462 6.0462 0 0 0-6.5098-2.9A6.0651 6.0651 0 0 0 4.9807 4.1818a5.9847 5.9847 0 0 0-3.9977 2.9 6.0462 6.0462 0 0 0 .7427 7.0966 5.98 5.98 0 0 0 .511 4.9107 6.051 6.051 0 0 0 6.5146 2.9001A5.9847 5.9847 0 0 0 13.2599 24a6.0557 6.0557 0 0 0 5.7718-4.2058 5.9894 5.9894 0 0 0 3.9977-2.9001 6.0557 6.0557 0 0 0-.7475-7.0729zm-9.022 12.6081a4.4755 4.4755 0 0 1-2.8764-1.0408l.1419-.0804 4.7783-2.7582a.7948.7948 0 0 0 .3927-.6813v-6.7369l2.02 1.1686a.071.071 0 0 1 .038.052v5.5826a4.504 4.504 0 0 1-4.4945 4.4944zm-9.6607-4.1254a4.4708 4.4708 0 0 1-.5346-3.0137l.142.0852 4.783 2.7582a.7712.7712 0 0 0 .7806 0l5.8428-3.3685v2.3324a.0804.0804 0 0 1-.0332.0615L9.74 19.9502a4.4992 4.4992 0 0 1-6.1408-1.6464zM2.3408 7.8956a4.485 4.485 0 0 1 2.3655-1.9728V11.6a.7664.7664 0 0 0 .3879.6765l5.8144 3.3543-2.0201 1.1685a.0757.0757 0 0 1-.071 0l-4.8303-2.7865A4.504 4.504 0 0 1 2.3408 7.8956zm16.5963 3.8558L13.1038 8.364 15.1192 7.2a.0757.0757 0 0 1 .071 0l4.8303 2.7913a4.4944 4.4944 0 0 1-.6765 8.1042v-5.6772a.79.79 0 0 0-.407-.667zm2.0107-3.0231l-.142-.0852-4.7735-2.7818a.7759.7759 0 0 0-.7854 0L9.409 9.2297V6.8974a.0662.0662 0 0 1 .0284-.0615l4.8303-2.7866a4.4992 4.4992 0 0 1 6.6802 4.66zM8.3065 12.863l-2.02-1.1638a.0804.0804 0 0 1-.038-.0567V6.0742a4.4992 4.4992 0 0 1 7.3757-3.4537l-.142.0805L8.704 5.459a.7948.7948 0 0 0-.3927.6813zm1.0976-2.3654l2.602-1.4998 2.6069 1.4998v2.9994l-2.5974 1.4997-2.6067-1.4997Z"/></svg>`;

// Gemini's spark (the path is simple-icons' "googlegemini", CC0) in the colours of Google's own mark: blue, washed with
// green, red and yellow from its left. The washes are gradients a fill names by id. Every drawing carries the same
// definitions under the same ids, so whichever one a reference resolves to paints alike, and the markup stays the
// same from one redraw to the next (Mithril rebuilds trusted markup whose text changes).
const GEMINI_SPARK =
  "M11.04 19.32Q12 21.51 12 24q0-2.49.93-4.68.96-2.19 2.58-3.81t3.81-2.55Q21.51 12 24 12q-2.49 0-4.68-.93a12.3 12.3 0 0 1-3.81-2.58 12.3 12.3 0 0 1-2.58-3.81Q12 2.49 12 0q0 2.49-.96 4.68-.93 2.19-2.55 3.81a12.3 12.3 0 0 1-3.81 2.58Q2.49 12 0 12q2.49 0 4.68.96 2.19.93 3.81 2.55t2.55 3.81";
const GEMINI = [
  `<svg width="{S}" height="{S}" viewBox="0 0 24 24" aria-hidden="true"><defs>`,
  `<linearGradient id="gemini-mark-green" gradientUnits="userSpaceOnUse" x1="7" x2="11" y1="15.5" y2="12">`,
  `<stop stop-color="#08B962"/><stop offset="1" stop-color="#08B962" stop-opacity="0"/></linearGradient>`,
  `<linearGradient id="gemini-mark-red" gradientUnits="userSpaceOnUse" x1="8" x2="11.5" y1="5.5" y2="11">`,
  `<stop stop-color="#F94543"/><stop offset="1" stop-color="#F94543" stop-opacity="0"/></linearGradient>`,
  `<linearGradient id="gemini-mark-yellow" gradientUnits="userSpaceOnUse" x1="3.5" x2="17.5" y1="13.5" y2="12">`,
  `<stop stop-color="#FABC12"/><stop offset=".46" stop-color="#FABC12" stop-opacity="0"/></linearGradient></defs>`,
  `<path fill="#3186FF" d="${GEMINI_SPARK}"/>`,
  `<path fill="url(#gemini-mark-green)" d="${GEMINI_SPARK}"/>`,
  `<path fill="url(#gemini-mark-red)" d="${GEMINI_SPARK}"/>`,
  `<path fill="url(#gemini-mark-yellow)" d="${GEMINI_SPARK}"/></svg>`,
].join("");

// Opencode Go has no published mark, so it gets a plain terminal-ish glyph in the
// brand slot rather than an empty column.
const OPENCODE = `<svg width="{S}" height="{S}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="4" width="19" height="16" rx="2.5"/><path d="m7 9.5 3 2.5-3 2.5"/><path d="M12.5 15h4.5"/></svg>`;

// A plain code glyph in Grok's brand slot rather than an empty column.
const GROK = `<svg width="{S}" height="{S}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m8 7-5 5 5 5"/><path d="m16 7 5 5-5 5"/><path d="m14 4-4 16"/></svg>`;

// A raw key, for "bring your own API key" -- deliberately not a brand, because the
// row is not one provider.
const API_KEY = `<svg width="{S}" height="{S}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7.5" cy="15.5" r="4"/><path d="m10.5 12.5 8-8"/><path d="m16 7 2.5 2.5"/><path d="m13.5 9.5 2.5 2.5"/></svg>`;

// OpenRouter's "OR" monogram, viewBox tight to the glyph so `meet` centres it in the square
// the row reserves.
const OPENROUTER = `<svg width="{S}" height="{S}" viewBox="0 1 63 45" aria-hidden="true"><path fill="#7624F4" fill-rule="evenodd" d="M21.5 3.2 L50 3.2 C57 3.2 62.4 8.6 62.4 15.5 L62.4 18.5 L48.3 28.1 L62.4 40.5 C62.9 42.9 60.7 44.6 57 44.6 L21.5 44.6 A20.7 20.7 0 0 1 21.5 3.2 Z M12.7 23.7 a11.6 11.6 0 1 0 23.2 0 a11.6 11.6 0 1 0 -23.2 0 Z"/></svg>`;

const MARKS_BY_LANE: Readonly<Record<string, string>> = {
  anthropic: ANTHROPIC,
  openai: OPENAI,
  google: GEMINI,
  grok: GROK,
  "opencode-go": OPENCODE,
  openrouter: OPENROUTER,
  "api-key": API_KEY,
};

/** The lane's brand mark as SVG markup, or "" when it has none. */
export function providerMark(laneId: string, size: number): string {
  const markup = MARKS_BY_LANE[laneId];
  return markup === undefined ? "" : markup.split("{S}").join(String(size));
}
