A new app's real version now takes its sketch's place sooner, and the chat does less by hand to get it there (MIND-967).

- The sketch's page is the real page. `build-app` has the chat draw the page in the app's own files (`assets/page.html`, `page.css`, `page.js`) against the routes the contract names, and a sketch-only script (`assets/sketch.js`) answers those routes from made-up data until the real ones exist. The page is no longer rewritten when the worker finishes.

- A sketch's copy of the user's fetched sample is no longer committed. It goes under the app's data directory (`data/.apps/<name>/sketch-data/`), is served to the sketch only while the app is a sketch, and is deleted once the sketch comes down, whether the app goes real or the idea is dropped.

- The contract is exact. `the-contract.md` has the chat state each route's status and the shape of what it answers, and `build-worker.md` has the worker build it to the letter and report only what could not be built as written. A crystallize pass may revise an app's routes, with the page's calls, when the quick build left them oddly organised.

- The worker starts sooner. `app_build.py launch` starts it as soon as the app has a name, before the app exists, so it is created and has read its guides by the time `app_build.py start` scaffolds the app and gives the build its contract. A worker whose launch failed partway is destroyed with the build.

- Going real is one command. `app_build.py go-real` merges the worker's branch into the live checkout, deletes the sketch's scripts, restarts the app and checks that its page loads cleanly on the real routes. When that check fails it puts the sketch's scripts back, so the user keeps a working sketch. The side checkout, `side --checked` and the chat's own private-copy check are gone; `take-over` replaces `side --with-worker` for a worker that cannot finish. An app the chat built itself after a design-first yes goes real through the same command, after the chat has called its routes on a private instance. A `done` that arrives before the chat has ended the turn that shows the sketch goes real in that turn. Once the real app is on screen the chat no longer tries it out by writing records to it.

- A contract change after the worker's `done` goes back to the worker. Each change names the report that says it is built (`done-after-change-<n>`), so a `done` that crossed with the change never lets the app go real without it: the chat's wait prints such a `done` and goes on waiting for the named one. A wait whose worker was replaced, or whose build was stopped, ends within a minute saying there is nothing to act on, without handing over a report that landed meanwhile. `app_build.py stop` also removes the build's own directory (its task, contract and reports).

- The worker's task carries how to report, and its `done` report no longer restates the routes. The chat's wait hands a report over within a second of it landing (`create_worker.py await --report-check-interval`).

- Checking code the workspace is not serving yet has one shared guide, `apps/verify/private-instance.md` (split out of `apps/verify.md`), which the build worker and a chat building an app itself both follow. It says an instance is stopped with `preview_app.py down` and never by name (`pkill -f` on an app's name also matches the live app and a chat's wait on the build), and how to call a route over records a fetch wrote, in the app's own process.

- `create_worker.py reply` no longer runs `mngr list` after a message to a worker the chat app's own agent list shows running with no `archived_at` label: only a stopped worker carries one to blank. A reply to a running worker, and with it `app_build.py start` and `amend`, returns several seconds sooner.

- `after-a-sketch.md` is now one file per case under `after-a-sketch/`, so `build-app`, `do-something-new` and `update-app` each read only their own.

- `mock_frame.py up` no longer says to open a window that is already showing the sketch.
