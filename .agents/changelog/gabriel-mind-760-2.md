Tightens the stop and reporting rules from the build-flow rewrite, after evals found agents following them in ways they did not intend.

- The one-line assumptions an agent states before building now come before its first progress step starts, where the user sees them, instead of partway through a step, where they fold away. The four build skills read `stopping-for-the-user.md` before that step for this. Each assumption is worded as the agent's choice and invites a correction ("Say if that's wrong"); a line that only describes the work does not count.

- The "which account" stop applies when the result changes with the account used. Using every account is a choice too, not a way around asking, unless the ask implies all of them.

- A harden worker's `Removes existing records:` line names content the user loses, at once or the next time the work runs: deleted, overwritten or replaced, including a file the user wrote by hand. A rewrite that keeps every value is not named, and the line holds only the loss or `none`.

- A worker's `Decisions made:` line lists only choices the user could see or would want reversed, not how the work is built. When a pass is done, the lead names each one and its alternative in the user's terms, rather than only saying the work is tested.
