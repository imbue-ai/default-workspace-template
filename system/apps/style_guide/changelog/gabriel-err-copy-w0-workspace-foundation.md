The Banners & toasts section shows a lasting toast beside the plain one, with its details behind "See details" and a Try again button, and the notice dialog in the Dialogs section shows its details. The toasts there are drawn with close buttons, which a plain toast shows only when the page asks for them.

Its demo toasts mount before its dialogs, as the shell's do, and a browser test checks that a lasting toast raised over an open dialog takes a press on its See details while the dialog stays open.

A redraw of the page no longer searches the whole document once per token caption for the theme's stylesheets (it reads the document's list of stylesheets instead), which had made every redraw take about a quarter of a second in tests and a pressed demo slow under load.
