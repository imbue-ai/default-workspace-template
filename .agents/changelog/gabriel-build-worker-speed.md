A new app's real version now takes its sketch's place sooner, and the chat does less by hand to get it there (MIND-967).

- The sketch's page is the real page. `build-app` has the chat draw the page in the app's own files (`assets/page.html`, `page.css`, `page.js`) against the routes the contract names, and a sketch-only script (`assets/sketch.js`) answers those routes from made-up data until the real ones exist. The page is no longer rewritten when the worker finishes.

- A sketch's copy of the user's fetched sample is no longer committed. It goes under the app's data directory (`data/.apps/<name>/sketch-data/`), is served to the sketch only while the app is a sketch, and is deleted once the sketch comes down, whether the app goes real or the idea is dropped.

- The contract is exact. `the-contract.md` has the chat state each route's status and the shape of what it answers, and `build-worker.md` has the worker build it to the letter and report only what could not be built as written. A crystallize pass may revise an app's routes, with the page's calls, when the quick build left them oddly organised.

- The worker starts sooner. `app_build.py launch` starts it as soon as the app has a name, before the app exists, so it is created and has read its guides by the time `app_build.py start` scaffolds the app and gives the build its contract. A worker whose launch failed partway is destroyed with the build.

- Going real is one command. `app_build.py go-real` merges the worker's branch into the live checkout, deletes the sketch's scripts, restarts the app and checks that its page loads cleanly on the real routes. When that check fails it puts the sketch's scripts back, so the user keeps a working sketch. The side checkout, `side --checked` and the chat's own private-copy check are gone; `take-over` replaces `side --with-worker` for a worker that cannot finish. An app the chat built itself after a design-first yes goes real through the same command.

- A contract change after the worker's `done` goes back to the worker. Each change names the report that says it is built (`done-after-change-<n>`), so a `done` that crossed with the change never lets the app go real without it. A wait whose worker was replaced, or whose build was stopped, ends within a minute saying there is nothing to act on.

- The worker's task carries how to report, its guide carries its one check as a script to fill in, and its `done` report no longer restates the routes. The chat's wait hands a report over within a second of it landing (`create_worker.py await --report-check-interval`).

- `after-a-sketch.md` is now one file per case under `after-a-sketch/`, so `build-app`, `do-something-new` and `update-app` each read only their own.

- `mock_frame.py up` no longer says to open a window that is already showing the sketch.
