# Design rubric

Visual and interaction quality. Does the thing look intentional, hold together
as one system, and stay legible everywhere a real person will open it?

## How to run it

Review in a real browser at desktop **and** mobile, light **and** dark. The
highest-value habit is *looking*: most real defects surface in a render, not in
a code review.

## Criteria

| # | Criterion | What "5" means |
|---|---|---|
| D1 | Typographic hierarchy | Clear display / body / label scale; the eye lands on the most important thing first. |
| D2 | Colour and contrast (light + dark) | Legible, calm, WCAG-AA text; correct and intentional in *both* themes. |
| D3 | Spacing and rhythm | Consistent gutters and vertical rhythm; generous but not empty; sections clearly grouped. |
| D4 | Iconography and components as a system | Icons, tiles, buttons, and pills read as one language, not assembled parts. |
| D5 | Signature element | One memorable, subject-specific element carries the identity; everything else stays quiet. |
| D6 | Component consistency | The same control looks and behaves the same everywhere. |
| D7 | Responsive layout | Holds from wide desktop down to ~390px with no overflow; primary actions stay reachable. |
| D8 | States designed | Empty, loading, error, and expanded/active states are all deliberately designed. |
| D9 | Accessibility | Visible keyboard focus, aria labels on icon-only controls, reduced motion respected, colour-scheme honoured. |
| D10 | Motion restraint | Motion is subtle, purposeful, and disable-able; no decoration that does not earn its place. |

## Defects this rubric has actually caught

- A `display` rule on a class silently overriding the `[hidden]` attribute, leaving an overlay stuck on screen and eating clicks -- caught by the very first screenshot.
- CSS-grid rows syncing height, so one expanded card stretches its neighbours (fix: `align-items: start`).
- A long unbroken string (URL or domain) overflowing its container on mobile (fix: `overflow-wrap: anywhere` plus width caps).
- A secondary section's lead text rendered at hero weight, competing with the real hero (fix: tone size, weight, and colour down for the demoted context).
