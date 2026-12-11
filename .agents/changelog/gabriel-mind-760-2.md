Tightens the stop and reporting rules from the build-flow rewrite, after evals found agents following them in ways they did not intend.

- The one-line assumptions an agent states before building now come before its first progress step starts, where the user sees them, instead of partway through a step, where they fold away. The four build skills read `stopping-for-the-user.md` before that step for this. Each assumption is worded as the agent's choice and invites a correction ("Say if that's wrong"); a line that only describes the work does not count.

- The "which account" stop applies when the result changes with the account used. Using every account is a choice too, not a way around asking, unless the ask implies all of them.

- A harden worker's `Removes existing records:` line names what the user loses, at once or the next time the work runs: content that would be gone or replaced and could not be made again from what is kept, including a file the user wrote by hand. A rewrite that keeps every value, and output the creation regenerates from records it keeps, are not named. The line holds only the loss or `none`.

- A worker's `Decisions made:` line lists only choices the user could see or would want reversed, not how the work is built. When a pass is done, the lead names each one and its alternative in the user's terms, rather than only saying the work is tested.

- When a worker's final report arrives, `create_worker.py await` says so and names where the lead reads how to handle it, and the crystallize, update and heal skills have the lead read what to tell the user before it tells them. A lead that had already merged a milestone used to handle the final report as one more merge and leave the worker's decisions out of its note.

- A harden worker never puts a deleting limit on a store that is the user's only copy of something (what they entered, or readings from a source that keeps no history). It bounds what surrounds the store, records how fast it grows, and uses compression or a free-space check when the disk is the worry. Keeping such a store whole is no longer reported as a decision, and a lead never offers the user an alternative that would delete records they have nowhere else.

- `fetch-process-show` starts its pipeline worker as soon as the data is fetched and processed, for a user who ruled out a sketch. The start was tied to the sketch alone, so such an ask started no worker.
