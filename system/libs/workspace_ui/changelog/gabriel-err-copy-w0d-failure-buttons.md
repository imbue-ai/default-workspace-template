Failure surfaces weigh their buttons one way: the first is primary and the rest secondary, and none is bare text. Toasts gain a hairline edge so they read over a dark surface.

- Two new `Button` variants for a dark surface, where the workspace colour may not read: `primary-inverse` (a light fill in the inverse surface's text colour) and `secondary-inverse` (an edge in its subtle text colour), each with its focus ring in the inverse text colour. The page kit draws them as `data-variant="primary-inverse"` and `"secondary-inverse"`.

- `FailureState` and the app contract's `mountFailureState` make their first button primary and the rest secondary: the surface's own way out ("Try again", "Start") leads where there is one, else the remedy ("Ask an agent to fix this", "Report a bug") does. With `onInverse` they take the dark pair, `primary-inverse` and `secondary-inverse`, instead of the secondary way out and `ghost-inverse` remedies.

- `FailureState` and `mountFailureState` take `moreActions`, further ways out of the surface's own ("Switch provider", "Remove this chat"), drawn after `action` and before the remedies in the same row, so a surface with several needs no second row of its own.

- A lasting toast's first button is `primary-inverse` and the rest `secondary-inverse`, in place of `ghost-inverse` buttons; its close stays the bare `ghost-inverse` icon.

- The app contract exports `failureButtonVariant(isFirst, isOnInverse)`, the rule these surfaces share, for a surface that draws its own failure buttons.

- Every toast, a floating `neutral-bold` banner from `bannerClass` (`Toasts`' and the chat's drop label) and the page kit's `.toast`, has a 1px edge in `content-inverse-subtle` beside its shadow, so it stands off a dark surface under it (the Screen's cover), where the shadow does not show.
