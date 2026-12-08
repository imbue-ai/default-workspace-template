# Lead-side proxy flow: a `final-creation` gate

CLEANUP: remove this file, and the `final-creation` entry that points at it in
`.agents/shared/references/lead-proxy.md` ("Deciding: answer gate yourself vs.
escalate"), once the floor (the oldest release a workspace updates from in one
pass) reaches the first release that carries this file. Every pass launched
under the earlier guides has ended by then.

A worker launched under the earlier guides ends its pass by asking the user to
approve the finished work, and waits. That approval is no longer asked for.

- **Answer the gate yourself, as a go-ahead**, without asking the user:

  ```bash
  uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py reply \
      --task-file <TASK_FILE> -m "Go ahead and save it."
  ```

  Then re-arm the poll.
- **Its `done` body is only "Committed on branch" or "Verified on branch".**
  The lines the `done` handling reads (`Undeclared couplings:`, `Flaky
  tests:`, `Phone:`, `Sharing:`) are in the gate's body instead, archived under
  `<REPORTS_DIR>/consumed/`.
- **It has no `User will notice:`, `Decisions made:` or `Retention:` line.**
  Work them out yourself from the gate's body and the branch's diff (`git diff
  HEAD...<WORKER_BRANCH>`) before you merge, and handle them as if the worker
  had written them.
