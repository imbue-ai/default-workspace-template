# Leading a harden pass: a `final-creation` gate

CLEANUP: remove this file, and the entry that points at it in
`.agents/shared/references/harden-lead.md` ("Polling and proxying"), once the
floor (the oldest release a workspace updates from in one pass) reaches the
first release that carries this file. Every pass launched under the earlier
guides has ended by then.

A worker launched under the earlier guides ends its pass by asking the user to
approve the finished work, and waits. That approval is no longer asked for.
Its `done` may also reach you after its gate was answered elsewhere: before
your workspace updated, or by the chat you took the pass over from.

- **Answer the gate yourself, as a go-ahead**, without asking the user:

  ```bash
  uv run --no-sync .agents/skills/launch-task/scripts/create_worker.py reply \
      --task-file <the pass's task file> -m "Go ahead and save it."
  ```

  Then re-arm the poll.
- **Its `done` body is only "Committed on branch" or "Verified on branch".**
  The lines `.agents/shared/references/lead-proxy.md` reads from a `done`
  (`Undeclared couplings:`, `Flaky tests:`, `Phone:`, `Sharing:`) are in the
  body of its last `final-creation` gate instead, archived under
  `reports/consumed/` in the runtime dir.
- **It has no `User will notice:`, `Decisions made:`, `Retention:` or
  `Removes existing records:` line.**
  Work them out yourself from the gate's body and the branch's diff (`git diff
  HEAD...<the worker's branch>`) before you merge, and handle them as if the
  worker had written them.
