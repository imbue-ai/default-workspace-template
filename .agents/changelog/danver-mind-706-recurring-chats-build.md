`update-self` tells one update from the next in the one Updates chat by its recurrence id (`MINDS_RECURRENCE_ID`), compared by equality. Where the record, the dispatch or the agent has none (an older build's), it matches by the chat's name, as before.

- The run record (`data/.state/update-apply/run.json`) carries `recurrence_id`. A write by the run's own agent stamps its id on the record when it has none, so a writer older than the field that dropped it mid-run has it put back; no write replaces an id, and other writers (the apply's mirror from another chat) stamp nothing.

- The id decides whether a record is the writer's own run or another's, the `run-status start` notes on what it carries over, whether the last dispatch (`last-dispatch.json`) started this run, and whether an apply stops the update's worker.

- `run-status verdict --recurrence-id ID`, for the dispatcher's STUCK write: it records on that recurrence's record, or on the one `--chat` names when the record has no id, and on another recurrence's record writes nothing and exits 1.

- The lease check reads a lease's `recurrence_id:`: your own earlier attempt when it is your id, held while an unarchived running or waiting agent carries it. A kept pass is set aside when `run.json`'s id is not yours.

- The helper `restart-self` detaches to restart the update's own chat holds its lead's recurrence id, and once the Updates chat runs another recurrence (a later update's lead) it restarts nothing and sends no note.

- The upgrade of stopped agents after an apply passes over a recurrence's archived agents (labelled both `archived_at` and `recurrence_id`), which never run again, so the ones a recurring chat keeps cannot push the ordinary stopped chats past the upgrade's time limit; a worker stopped with `mngr stop --archive` is still upgraded, since a reply revives it.

- `run-status resume-chats` neither starts nor tells a paused agent that its recurring chat archived during the pause (a routine's next run can replace a paused routine chat).

- What a takeover of a pass whose holder is gone assigns, closes and carries on moves from SKILL.md's Step 1 to `references/taking-over-a-pass.md`, which that rule names, so SKILL.md keeps within its size limit beside the pointer to the recurring lease's rules.

The Caretaker's skill no longer tells its agent to show its own chat window after its introduction or its hello, as the chat app raises a recurring chat's window itself at every recurrence. It and the `manage-routines` skill say that each run of a routine is a new agent in the routine's one chat, carrying nothing of the earlier runs but what they wrote to disk, where they said the runner clears the chat with `/clear`.

`migrate-workspace` recreates a source agent without its `recurrence_id` and `recurrence_seq` labels, which tie it to the source workspace's recurring chat, as its chat's `chat_id` and `chat_seq` do, and leaves the chat app's `recurring_chats.json` behind with its other files that name the source's chats by id.
