/**
 * The pictures of a theme that draws no icons of its own, in the hand-drawn look and the palette of the
 * app icons (`docs/system/app-icons.md`).
 */

/** A built-in theme's: the workspace's own mark, a figure on a tile. */
export const IMBUE_MARK_MARKUP =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 216" fill="none" aria-hidden="true">' +
  '<rect width="216" height="216" rx="69.12" fill="#F5D6A0"/>' +
  '<g clip-path="url(#imbue-mark-tile)">' +
  '<g transform="scale(4.5) translate(-8 -5)">' +
  '<path d="M43.5165 53.0001C43.5145 52.8778 43.5128 52.7518 43.5113 52.6218C43.489 50.6402 43.0172 47.8613 42.2647 46.2149C41.5123 44.5685 40.1415 42.7209 39.1979 41.7375C37.3329 39.8006 35.987 38.1343 36.1086 36.5052C36.2055 35.1916 37.3006 33.8978 39.3891 32.1769C42.4311 29.6687 43.5685 25.7824 43.0966 22.3058C42.5478 18.3002 39.3965 14.6076 34.651 14.6001C27.0148 14.5902 21.6385 19.8572 20.7842 26.063C20.3074 29.5272 22.376 32.3308 23.9455 33.7488C26.1308 35.7255 26.4139 36.4556 26.4685 37.5731C26.5231 38.6334 25.1126 39.9719 23.4488 41.4768C21.6037 43.1456 20.223 44.7299 18.661 47.0443C17.3761 48.9509 16.338 50.9454 15.5088 53.0001H43.5165Z" fill="#F50D00"/>' +
  "</g>" +
  "</g>" +
  '<defs><clipPath id="imbue-mark-tile"><rect width="216" height="216" rx="69.12"/></clipPath></defs>' +
  "</svg>";

/** One added to the workspace: a wide brush and a thin one standing side by side, each a single shape in
 *  a single colour, with no tile behind them, since the theme chooser's own tile is what they sit on. */

export const THEME_BRUSHES_MARKUP =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="9 16 186 186" fill="none" aria-hidden="true">' +
  '<path d="M45 26C56 21 67 25 77 22C88 20 98 25 107 23C109 46 108 71 106 97C105 105 97 107 89 109C88 136 88 161 86 185C84 197 69 198 66 186C64 161 64 135 63 109C55 107 47 105 46 96C44 72 43 48 45 26Z" fill="#E4999A"/>' +
  '<path d="M151 20C158 39 163 60 161 81C160 90 156 95 157 102C158 131 158 161 156 187C154 198 144 198 143 187C142 161 142 131 143 102C144 95 140 90 140 81C139 60 144 39 151 20Z" fill="#8EAFCB"/>' +
  "</svg>";
