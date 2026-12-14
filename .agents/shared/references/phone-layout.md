# Phone layout

Rules for an app page that has to work on a phone: its full-height root, its
viewport tag, the soft keyboard, pull-to-refresh, long press, and an app
installed to the home screen. Each rule carries the measurement behind it.

Every number here was measured in two browsers, each both in a regular tab
and as an app added to the home screen:

- Chrome 158 on Android 15: a Pixel 7 emulator calibrated against a real
  Pixel, 411x914 CSS px, 3-button navigation, Gboard.
- Safari on iOS 27.2: an iPhone 17 simulator, 402x874.
- Firefox 160 on the same Android emulator.

The pixel values are evidence from those two screen sizes, not targets: other
phones give other numbers. What carries over is which unit, tag or event to
use.

## Contents

- The full-height root: `100svh`
- The viewport tag and the keyboard
- Pull-to-refresh
- Long press
- Installed apps: standalone or fullscreen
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
- **In iOS Safari**, `100vh` and `100lvh` are too tall too: 754 px on a
  714 px viewport in a tab, and 874 px on 812 px in a Home Screen web app
  with `viewport-fit=cover`. `100svh` and `100dvh` measured right there.
- **In Android Firefox**, `100vh` and `100lvh` are too tall in a tab (820 px
  on 755 px); in an installed app every unit measured right.
- `100svh` measured right in all of these, on every load. Under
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

On iOS the keyboard shrinks `innerHeight` (812 to 416 px in a Home Screen
web app), but `100svh` stays at 812. iOS pans the page instead, so the
composer stays visible above the keyboard and the top bar scrolls out of
view.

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

- `user-select: none` (with `-webkit-user-select: none`) is what removes all
  three on Android. On iOS it also removes the selection and its
  Copy / Look Up / Translate callout.
- `-webkit-touch-callout: none` changes nothing on text on either platform.
- `preventDefault()` in a `contextmenu` handler removes only the toolbar in
  Android Chrome, where the text is still selected and Touch-to-Search still
  opens. In Android Firefox it removes the selection too.
- **Open the element's own menu from a hold timer, not from `contextmenu`.**
  Android Chrome and Firefox fire `contextmenu` after about 500 ms of holding, but iOS Safari
  never fires it on a long press. A menu that waits for it never opens on an
  iPhone. Since `user-select: none` has also removed the system selection,
  the long press then does nothing at all. Start a timer of about 500 ms on
  `pointerdown`, cancel it on `pointerup`, `pointercancel` or a move of more
  than a few pixels, and open the menu when it fires. That measured right in
  all three browsers. Keep a `contextmenu` handler only to `preventDefault()` on
  Android, and for a right click on a desktop.

Keep text selectable wherever people read or copy it: put `user-select: none`
on the long-press target only, never on a whole page or column.

## Installed apps: standalone or fullscreen

An app added to the home screen opens as its web manifest's `"display"`
says. Choose one of two:

- **`"standalone"`**, the default and right for most apps (chat, trackers,
  dashboards, forms): no browser toolbar, and the phone's status bar and
  navigation bar stay visible, with the page between them.
- **`"fullscreen"`**, for a reader, a game or a kiosk-style screen: both
  system bars are hidden, so the clock, battery and notifications are gone
  until a swipe from the edge, and that swipe competes with the app's own
  gestures near the edges.

No Android browser draws a page behind visible system bars. With
`viewport-fit=cover`, a standalone app in Chrome and in Firefox still starts
below the status bar with insets of 0. What makes standalone look edge to
edge is the bar's colour:

- Chrome paints the status bar and the navigation bar in the manifest's
  `"theme_color"`, and Firefox paints the status bar.
- Set `"theme_color"` to the colour of the page's top edge (its top bar, or
  the background if it has none), and the bar reads as part of the app.
- Changing `<meta name="theme-color">` at runtime, and a dark-mode bar
  colour, are unmeasured.

On iOS a Home Screen web app with `viewport-fit=cover` also starts below the
status bar, but it has a bottom inset for the home indicator (34 px on an
iPhone 17). So keep `viewport-fit=cover` and pad by the insets in standalone
too. Whether iOS honours `"fullscreen"`, and what
`apple-mobile-web-app-status-bar-style` does, are unmeasured.

A fullscreen app behaves differently per browser:

- **Android Chrome** draws the page into the cutout strip at the top: the
  page is the whole screen (914 px) with a top inset (52 px).
- **Android Firefox** leaves the cutout strip unused: the page starts below
  it (868 px) with insets of 0.
- **Without `viewport-fit=cover`**, Chrome also stops below the cutout.
- **Bars swiped in:** in Chrome the system bars come back over the page for
  about a second. The page shrinks to the standalone size with insets of 0,
  while `(display-mode: fullscreen)` still matches.

So in fullscreen, pad by `env(safe-area-inset-*)` and lay out from the
insets and the viewport, never from the display mode. Keep anything that
must always be reachable (a back or close control) away from the edges a
swipe brings the bars in from.

A scaffolded app has the standalone setup from the start:

- **The manifest.** Its runner serves `/manifest.webmanifest`
  (`"display": DISPLAY_MODE`, `"theme_color": THEME_COLOR`), with PNG icons
  at 192 and 512, plain and maskable, rendered from its `icon.svg`.
- **The links.** Every page links the manifest.
- **The padding.** The starter page pads its body by the four insets.

Keep the manifest, and keep padding by the insets as the page grows. To
switch an app to fullscreen, set `DISPLAY_MODE = "fullscreen"`. When the
page's top edge changes colour, change `THEME_COLOR`. What makes it install:

- **The manifest link carries `crossorigin="use-credentials"`.** A browser
  fetches a manifest without cookies unless the link asks for them, and a
  shared workspace's gateway refuses a request with no cookie, so without it
  the app is not installable through a share link.
- **PNG icons at 192 and 512, with a maskable one.** Android Chrome needs
  both sizes to install the app as a real Android app (a WebAPK), and uses
  the maskable one for the launcher's own icon shape.
- **A phone keeps the manifest it installed from.** A changed
  `"display"` or `"theme_color"` reaches an installed app only when the
  browser updates its copy, on the browser's own schedule. Remove and re-add
  the app to see a change at once.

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
