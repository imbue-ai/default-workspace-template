The `caretaker` skill is the nightly Caretaker's: it reads the brief its check leaves and does what the brief gives reasons for.

- One consent replaces the four permissions. The first message says what the Caretaker is, what the check found, asks whether the user wants it looking after the workspace overnight, and states the quiet hours it would work in, asking for hours the user is unlikely to be using the workspace if those do not suit (it names automatic updates only when the workspace updates itself). That message is the whole turn: the check shows the chat and notifies the user. A yes, a no, or different hours are recorded with the `caretaker` command; after a yes it repairs what it had left alone in the same turn, and leaves harden passes for quiet hours.

- With a yes it repairs what the check found the night it is found: a failing routine from the brief `routines fix-brief` prints, a crashed service by restarting or fixing it. It deletes nothing: a nearly full disk is described and left to the user. It asks only before something that cannot be undone.

- It leads harden passes itself, one at a time and oldest unhardened work first, through `crystallize-creation` or `update-creation`: it commits unsaved work first, answers the worker's questions, merges and marks a finished pass without asking (another chat's editing lease is not waited out unless that chat is in a turn right then, and when nothing can say, the merge waits for the next night; its unsaved work is committed and the pass caught up first), and resumes a pass an earlier night left in flight. A critical app's result lands through the update apply.

- The night ends with a summary as the chat's last message, telling only what that run did and offering to put any pass back, and a notification unless there is no news.

- Every harden pass records what it covered: the shared lead reference and `update-app`'s careful flow run `app-manifest mark-hardened` after the merge or the apply. `update-app` says to move that marker when an app's or service's folder is renamed, and `migrate-workspace` leaves the markers behind, since the commits they name are not in the new workspace's history. `manage-routines` describes the nightly check-up.

- It tidies what agents left alone (`references/tickets.md`): it closes editing leases whose holder is not busy (no turn in flight and no background task it is waiting on, as the chat app lists it, or mngr and the background-task markers when it cannot), repairs a chat app that cannot list the agents and pass tickets whose worker is gone, fixes or closes stale tickets (with evidence for one already resolved), and gathers built-in issues, from tickets and from report files never sent, into one report to Imbue that it sends when the user asks.

- `check-app-errors`'s scan sets up logging when it runs as a program, not inside `main()`, so a test that calls `main()` no longer leaves later tests' log lines failing into their captured output.
