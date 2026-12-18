# A lease taken in a recurring chat

In a recurring chat `tk` stamps the lease you take with your
`$MINDS_RECURRENCE_ID`, which is how the next update tells it from its own.
Every update in the Updates chat runs under the same name, so a lease that
names a recurrence (`recurrence_id: <id>`) is decided by that id alone, never
by its holder's name. These are the first two rules:

- **Your own**: the id is your `$MINDS_RECURRENCE_ID`. An earlier attempt of
  this run's. `tk close <id> "Superseded: its holder is gone."`.
- **A live holder**: an agent listed by
  `mngr list --format "{name}	{state}	{labels.recurrence_id}	{labels.archived_at}"`
  carries that id, has no `archived_at`, and is `RUNNING`, `RUNNING_BACKGROUND`,
  `WAITING` or `STARTING` (still being created).
  Another pass is live. Tell the user an update is already under way and end,
  recording nothing.

<!-- CLEANUP: once the oldest release the app updates in place records the
holder's recurrence_id on a lease taken in a recurring chat, a lease with none
is another run's whenever you have a $MINDS_RECURRENCE_ID, and the first two
rules of SKILL.md's Step 1, which match by name, stay only for a run outside a
recurring chat. -->
