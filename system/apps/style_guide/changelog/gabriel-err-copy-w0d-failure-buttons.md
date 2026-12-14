The Style Guide shows the failure-button rule and the toast edge for review.

- Buttons: the dark surface's row shows `primary-inverse` and `secondary-inverse` beside `ghost-inverse`.

- Banners & toasts: a lasting toast with its buttons (Try again leading, "Ask an agent to fix this" after it) in place on the page and over a dark cover, and the section says how a toast's buttons are weighed and why it has an edge.

- Page patterns: the failure states draw their first button primary and the rest secondary, and a new inline failure state on a dark cover with no way out of its own shows its remedy leading.

- The page kit sample's toast carries the dark pair and a close, a second toast sits over a dark cover, and a third failure state is drawn by `mountFailureState` on a dark cover.

- The page's own toast stack is marked `page-toasts`, so its tests and the layers browser test find it apart from the demo toasts.
