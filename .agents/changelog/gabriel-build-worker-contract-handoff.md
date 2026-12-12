A build worker reports sooner, by losing the waits around its own turns (MIND-967).

- The worker takes the app and its contract itself. It ends its getting ready with `app_build.py take-contract`, which waits until the lead has scaffolded the app, takes that commit into the worker's checkout, fills the app's venv, and prints the contract with the scaffolded `runner.py`. `app_build.py start` no longer sends the contract as a message: a message waits for the worker's turn to end, and the hooks that run at the end of a worker's turn take about nine seconds. The lead's wait still sends the contract as a message to a worker that has not taken it within 45 seconds of the app existing.

- One progress step covers a worker's whole build. `build-worker.md` has the worker declare it while it gets ready and close it after its report is delivered, in place of a step each for building, checking and reporting.

- `preview_app.py check` is one command for calling routes the workspace is not serving yet: it boots a private instance from a checkout, makes each `--call '<METHOD> <path> [<json body>]'` in turn, prints its status and body, and takes the instance down. `{2.id}` in a later call stands for a field of what an earlier call answered. `apps/verify/private-instance.md` leads with it, and the build worker and a chat building an app itself use it in place of a script of their own.
