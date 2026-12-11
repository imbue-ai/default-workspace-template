A new app is built for real from the start, by a background worker, while the chat draws the sketch and takes the user's reactions to it. The real app takes the sketch's place when it is ready, whether or not the user said yes; waiting for a yes left people on sketches.

- `build-app` has eight steps: decide what blocks, write the contract (the routes and each record's shape, in `references/the-contract.md`), start the build, show the sketch, take reactions while the worker builds, join the build and go real, ask whether the working app is right, hand off to the harden pass. The chat owns the page and the worker owns the routes, the storage and the fetch (`references/build-worker.md`). `references/leading-the-build.md` is the chat's side: contract changes, a redirect, the worker's reports, the join, a stuck worker, a dropped idea.

- `app_build.py` is the build's one command. `start` scaffolds the app (the scaffold command is unchanged), commits it, and launches the worker in the background with the chat's wait armed. `amend` sends a contract change to the worker and records it; `relaunch` replaces the worker and names the old branch as a reference; `side` joins the worker's build to the page in a side checkout while the running app keeps serving the sketch; `go-real` merges it, restarts the app, closes the sketch's window and opens the app's own; `stop` discards the build. `go-real` refuses a side checkout that was not recorded as checked at its current commit.

- An app that would act on the user's real accounts, or whose spend question is unanswered, is held: it is prepared in the side checkout and replaces the sketch only on the user's word.

- The sketch's window has two more states. `mock_frame.py finalizing` shows the avatar working and "Finalizing your app" between the user's yes and the real app opening, and says the work stopped once neither the chat nor the worker is busy. `mock_frame.py ready-to-switch` keeps the sketch with "Ready when you are" and a "Use the real app" button for a held app. The sketch's accept button says "Looks good".

- `after-a-sketch.md` is rewritten around three cases: a sketch with the real thing being built behind it (every change goes into the sketch at once), one with nothing behind it (a yes builds, a small change gets "build for real or keep sketching?", a big change gets another sketch), and a preview of a change to an existing app (unchanged).

- An app over fetched data gets the same one worker. `fetch-process-show` no longer starts a pipeline worker: it hands `build-app` the sample and its staged fetch scripts, and the worker turns them into a fetch entry point inside the app. A metered step runs on the sample only until the user agrees; the worker's estimate reaches the chat in a report that does not stop it, and the chat asks at once.

- The chat records each requirement that changed after the build started. A crystallize pass on an app is given that list and decides the app's structure as if it had known all of them from the start, keeping behaviour and stored records (`op-crystallize.md`, `harden-lead.md`). The fetch entry point is hardened with the app (`type-app.md`).

- A worker's milestone may be a note with nothing to merge (`worker-reporting.md`, `lead-proxy/milestones.md`): the build worker's `contract-change` and `spend-estimate`.

- `create_worker.py launch --exclude-unclean` creates the worker from the committed tip alone, for a launcher that keeps editing its checkout while the launch runs.
