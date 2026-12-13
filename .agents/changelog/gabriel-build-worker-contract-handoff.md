A build worker spends less of its time on things that are not building (MIND-967).

- One progress step covers a worker's whole build. `build-worker.md` has the worker declare it while it gets ready, start it when the contract arrives, and close it after its report is delivered, in place of a step each for building, checking and reporting.

- `preview_app.py check` is one command for calling routes the workspace is not serving yet: it boots a private instance from a checkout, makes each `--call '<METHOD> <path> [<json body>]'` in turn, prints its status and body, and takes the instance down. `{2.id}` in a later call stands for a field of what an earlier call answered. `apps/verify/private-instance.md` leads with it, and the build worker and a chat building an app itself use it in place of a script of their own.
