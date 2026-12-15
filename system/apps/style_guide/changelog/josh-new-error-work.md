The Banners & toasts section shows a lasting toast beside the plain one, with its details behind "See details" and a Try again button, and the notice dialog in the Dialogs section shows its details. The toasts there are drawn with close buttons, which a plain toast shows only when the page asks for them.

Its demo toasts mount before its dialogs, as the shell's do, and a browser test checks that a lasting toast raised over an open dialog takes a press on its See details while the dialog stays open.

A redraw of the page no longer searches the whole document once per token caption for the theme's stylesheets (it reads the document's list of stylesheets instead), which had made every redraw take about a quarter of a second in tests and a pressed demo slow under load.

The Page patterns section shows the shared in-page failure state (`FailureState`): page-sized under the empty state, with its sentence, See details, Try again and "Ask an agent to fix this", inline in a section, where no agent is asked, with "Report a bug" and its bug icon, and on a dark cover (`onInverse`).

The page kit sample draws the same failure state with the app contract's `mountFailureState`, page-sized and in a narrow sidebar (the app now serves `/_static/app_contract.js` beside the kit), a narrow-sidebar demo joins the page patterns, and browser tests check that See details stays put and reads left-aligned when opened, that the page kit's See details draws the library's chevron, that the inline form fits a 208px sidebar, and that a page that is only the failure state centres it in the window.

The Style Guide shows the failure-button rule and the toast edge for review.

- Buttons: the dark surface's row shows `primary-inverse` and `secondary-inverse` beside `ghost-inverse`.

- Banners & toasts: a lasting toast with its buttons (Try again leading, "Ask an agent to fix this" after it) in place on the page and over a dark cover, and the section says how a toast's buttons are weighed and why it has an edge.

- Page patterns: the failure states draw their first button primary and the rest secondary, and a new inline failure state on a dark cover with no way out of its own shows its remedy leading.

- The page kit sample's toast carries the dark pair and a close, a second toast sits over a dark cover, and a third failure state is drawn by `mountFailureState` on a dark cover.

- The page's own toast stack is marked `page-toasts`, so its tests and the layers browser test find it apart from the demo toasts.
