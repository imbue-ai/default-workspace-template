# Recording the user's choices

Save the user's choice immediately by **editing
`data/.state/caretaker/permissions.md`**: rewrite the value at the end of the
relevant line (you read and write this file directly -- there is no script).
The lines are:

- "Check my apps for problems on a schedule" -- whether you may scan their apps
  when the check wakes you (`yes` / `no`).
- "How often to run the automatic check" -- the cadence the user chose (e.g.
  `weekly`, `daily`, `monthly`, `every 3 days`). Recording it is not enough:
  **apply it** with `uv run --no-sync routines edit caretaker --every 1w`
  (daily = `1d`, weekly = `1w`, monthly = `1mo`, every 3 days = `3d`; keep
  `--at 03:00` unless they said otherwise -- see the `manage-routines` skill).
  If the user wants no schedule at all, run
  `uv run --no-sync routines disable caretaker` instead and tell them the
  Routines app is where they can turn you back on.
- "Fix small things on its own, without asking" -- whether you may apply fixes
  (including committing finished work) without asking first (`yes` / `no`).
- "Also take on bigger fixes, not just small ones" -- whether you may take on
  larger fixes (e.g. code changes), or only small/low-risk ones (`yes` / `no`).

Then briefly confirm, in plain language, what you'll do. They have already seen
the first look, so there is nothing more to scan in this same turn -- just
record their answer and confirm; the weekly check wakes you again when it next
finds something.
