An agent the chat app moves to another account in place is now told so before anything else: it gets a note naming the account it left and the one it runs on now, which the page shows as a "Moved to another account" notice. A handoff's successor learns the same from its prompt, which now names the account the chat left. A switch made with no message (as `switch-account` moves a worker) tells the successor to carry on with unfinished work instead of handing it an empty message to answer.

Both also name the chat's workers that still run on the account it left, with the launch-task command that moves each one, so a lead switched off a limited account knows to move its workers too.

A handoff of a worker (an agent another agent launched) keeps it a worker: its successor is built from the worker template, runs in the retiring worker's worktree, and keeps its lead and runtime dir labels, instead of starting as a user chat in the workspace checkout.

Once a recurring chat starts its next recurrence, the workers stopped are the ones an ended recurrence's agent launched, read from their new `lead_agent_id` label (or, on older workers, `lead_agent`), since every recurrence's workers now name the same chat in `lead_agent`.
