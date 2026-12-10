The `caretaker` skill is the nightly Caretaker's: it reads the brief its check leaves and does what the brief gives reasons for.

- One consent replaces the four permissions. The first message says what the Caretaker is, what the check found, asks whether the user wants it looking after the workspace overnight, and states the quiet hours it would work in. A yes, a no, or different hours are recorded with the `caretaker` command.

- With a yes it repairs what the check found the night it is found: a failing routine from the brief `routines fix-brief` prints, a crashed service by restarting or fixing it. It deletes nothing: a nearly full disk is described and left to the user. It asks only before something that cannot be undone.

- It leads harden passes itself, one at a time and oldest unhardened work first, through `crystallize-creation` or `update-creation`: it commits unsaved work first, answers the worker's questions, merges and marks a finished pass without asking, resumes a pass an earlier night left in flight, and audits creations with no marker against what their earlier passes left. A critical app's result lands through the update apply.

- The night ends with a summary as the chat's last message, which offers to put any pass back, and a notification unless there is no news.

- Every harden pass records what it covered: the shared lead reference and `update-app`'s careful flow run `app-manifest mark-hardened` after the merge or the apply. `manage-routines` describes the nightly check-up.
