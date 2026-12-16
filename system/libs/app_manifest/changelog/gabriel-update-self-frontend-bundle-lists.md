The npm workspace reader, the build-stamp parser and the "is this install current" check move into `npm_workspace.py`, a standard-library-only module that update-self keeps a byte-identical copy of, so the update apply and `ensure-frontends` read the frontends, their libraries and their stamps with the same code. `workspace_graph` and `frontends.py` now use it, with no change in what they report.

The chat bundle's build stamp now covers the `workspace_voice` dictation library, so `ensure-frontends` checks that library against the stamp rather than only by its git status and file times.
