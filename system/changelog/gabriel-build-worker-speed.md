- `verify_app.py --loads-cleanly` renders the app's page and fails on a script error, or on a request to the app that fails, while the page loads. The marker is then looked for in the page as rendered, where text a script draws is too. `build-app` uses it in place of a hand-written check when a new app's real version takes its sketch's place (MIND-967).

- The workspace ignores `sketch-data/` at any depth: a new app's sketch keeps its copy of the user's fetched sample there, so it is never committed.
