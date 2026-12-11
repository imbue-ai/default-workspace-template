The Caretaker's check is now nightly, on by default, and a typed package (`caretaker check`, replacing `caretaker_check.sh`). The routine is "Nightly check-up" and runs when the workspace's quiet hours open; a user who had switched the old one off stays off.

- It asks first: the first nightly check after the routine arrives (never the minute a workspace is created) wakes the Caretaker's chat to introduce itself, say what it found and ask one question, and nothing is changed until the user says yes. Unanswered, it asks again at most once a week, or the night a new problem turns up. A no turns the routine off.

- On the nights it asks, the check shows the Caretaker's chat window and notifies the user, filed under the chat, once the chat's turn is over.

- With a yes, the chat is woken only when there is something to do: a new or changed problem (a routine that needs attention, a service down when it should be running, a disk at 85% or more), a harden pass left in flight, or, inside quiet hours, a creation no harden pass has covered. Hard errors in the service logs and processes stopped for memory are gathered into one weekly note; each log is scanned from where the last note's scan stopped, so an error is told once. Services and logs are read through `app_error_scan`, the survey `check-app-errors` reports. A problem wakes the chat once, and again only when it changes.

- The Caretaker records its work through `caretaker consent`, `quiet-hours`, `finding`, `next-pass` and `pass`; `caretaker in-turn <name>` says whether an agent has a turn in flight; its state is `data/.state/caretaker/state.json`, and the brief of each wake is `briefing.json` beside it. An old `permissions.md` is ignored.

- Once in each workspace, whatever the user's answer, the check writes the markers of harden passes that ran before markers existed, so those creations are not hardened again from scratch.

- Quiet hours are the hours an automatic update may start in, 02:00 to 05:00 unless the account or the workspace says otherwise. `caretaker quiet-hours set` gives the workspace hours of its own, which its automatic updates follow when it has them on, and the check keeps the routine's time at their start, in the routine's state, so the routine's file is never rewritten or committed for it.

- With a yes, the check also finds what was left alone: open tickets nobody has changed for a day (typed as editing leases, pass tickets or anything else, each with whether its holder and worker are busy, idle, archived or gone in the chat app's agent listing) and report files left in flows' scratch folders. Each wakes the chat once, and again only if it changes, or, for a lease or pass ticket left open, a week later (the next night, when the listing could not be read). Built-in issues the Caretaker finds wait in a pending report (`caretaker report add|show|sent`) until the user asks for it to be sent.
