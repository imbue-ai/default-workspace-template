# Phone layout

Rules for an app page that has to work on a phone: its full-height root, its
viewport tag, the soft keyboard, pull-to-refresh, long press, and an app
installed to the home screen. Each rule carries the measurement behind it.

Every number here was measured in Chrome 158 on Android 15 (a Pixel 7
emulator calibrated against a real Pixel: 411x914 CSS px, 3-button
navigation, Gboard), both in a regular tab and in an app installed from
Chrome to the home screen. Firefox and iOS Safari are not measured yet: where
a rule names them, it is what the rule is expected to do there, not what was
seen.

## Contents

- The full-height root: `100svh`
- The viewport tag and the keyboard
- Pull-to-refresh
- Long press
- Installed full screen
- What the workspace's browser cannot show

## The full-height root: `100svh`

Size a root that fills the screen (an app shell with a top bar, a scroller
and a bottom bar or composer) with `100svh` (Tailwind `h-svh`). Never with
`100vh`, `100dvh` or `100lvh`, nor Tailwind's `h-screen` (which is `100vh`)
or `h-dvh`:

- **In a regular Chrome tab**, `100vh` is the large viewport, the one with the
  toolbar hidden: 814 px on a 758 px `innerHeight`. A page whose root does not
  scroll (`overflow: hidden` on the body, as the workspace's shared
  `base.css` sets) never collapses the toolbar, so its bottom 56 px stays off
  screen: the last row is clipped and the scrollbar runs past the edge.
- **In an app installed from Android Chrome**, `100vh`, `100dvh` and `100lvh`
  all resolve at load as if a 56 px toolbar were there (870 px on an 814 px
  screen), and a rule-matched height keeps that value. It happened on every
  load (reload, pull-to-refresh, navigation, cold launch), not now and then. A
  composer pinned to the bottom sits at 818-862, below the screen, so a tap
  there misses the input and the keyboard never opens.
- `100svh` measured right in both, on every load. Under
  `interactive-widget=resizes-content` (below) it also shrinks with the
  keyboard, so a root sized with it keeps the composer visible with no
  script. A JS `innerHeight` variable also works, at the cost of a script.

A page whose content is simply longer than the screen, with the document
itself scrolling, needs no full-height root at all.

## The viewport tag and the keyboard

```html
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
```

`viewport-fit=cover` lets the page draw under the status bar and cutout, so
pad what must stay clear of them with `env(safe-area-inset-top)` and
`env(safe-area-inset-bottom)` (and left/right for landscape).
`interactive-widget` decides what the soft keyboard does to the page
(standalone, a 352 px Gboard on an 814 px screen):

| `interactive-widget` | `innerHeight` | composer at the bottom |
|---|---|---|
| `resizes-content` | 462 | stays visible: a `100svh` root follows it |
| `resizes-visual`, or none (the default) | 814 (the visual viewport is 462) | visible because the page pans up, and the top bar scrolls away |
| `overlays-content` | 814 | hidden under the keyboard |

## Pull-to-refresh

Do not put `overflow: hidden` on `html` and `body` to stop pull-to-refresh
from shifting the page: it disables native pull-to-refresh outright (0 of 5
pulls reloaded). The shifting comes from a root taller than the screen; with
a `100svh` root and the page left scrollable, native pull-to-refresh reloaded
5 of 5 times and nothing shifted. A hand-written pull-to-refresh is not
needed.

## Long press

A long press on text selects it, shows Android's text toolbar, and opens
Touch-to-Search. On an element whose long press does something of its own (a
message bubble's menu, a draggable tile):

- `user-select: none` is what removes all three on Android.
- `-webkit-touch-callout: none` has no effect on Android. It is for iOS
  Safari (unmeasured); keep it beside `user-select: none` if you want iOS
  covered.
- `preventDefault()` in a `contextmenu` handler removes only the toolbar; the
  text is still selected and Touch-to-Search still opens.
- `contextmenu` fires after about 500 ms of holding, which is the hook for
  the element's own menu.

Keep text selectable wherever people read or copy it: put `user-select: none`
on the long-press target only, never on a whole page or column.

## Installed full screen

A web manifest with `"display": "fullscreen"`, with the page's
`viewport-fit=cover`, gives a page 914 px tall with a 52 px top inset: pad
with `env(safe-area-inset-top)`. Swiping the system bars in makes the page
814 px with insets of 0 for about a second, while
`(display-mode: fullscreen)` still matches, so lay out from the insets and the
viewport, not from the display mode. Without `viewport-fit=cover` the page
stops below the cutout (862 px).

## What the workspace's browser cannot show

Fortress, the Playwright browser agents test with, is not a phone, even in a
phone-sized context with `is_mobile=True`:

- `vh`, `svh`, `dvh` and `lvh` all equal `innerHeight`, so the wrong unit
  passes.
- Safe-area insets are 0, and `display-mode` is always `browser`: no
  installed app, fullscreen or system bars.
- The device pixel ratio is 2 and the screen size is a random desktop size.
- There is no soft keyboard, so `interactive-widget` does nothing.
- There is no long-press UI (selection handles, the text toolbar,
  Touch-to-Search), and a Playwright tap fires selection events a real tap
  does not.

So check these statically, and leave the rest to a real device:

- Grep the page's CSS and markup for `100vh`, `100dvh`, `100lvh`, `h-screen`
  and `h-dvh` on a full-height root.
- Read the viewport tag for the four parts above.
- Check `user-select: none` on every element with a long-press action, and
  that reading text has none.
- An installable page can be checked over CDP:
  `Page.getAppManifest` returns the manifest the page links and
  `Page.getInstallabilityErrors` says why it would not install.

Name what needs a real phone (the keyboard, pull-to-refresh, an installed
app) in your report rather than calling it verified.
