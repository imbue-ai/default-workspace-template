Visiting agents: a second invite adds to an agent's access, a join proves it holds its key, an owner can change an agent's apps, and invites last a day and can be cancelled.

- A join from a machine that had already joined is merged into the access it had, and never takes any away: two lists of apps become their union, and the whole workspace on either side is the whole workspace. The agent keeps its id, its first name and its first granter, and the later of the two expiries. The join answer and the helper say what the agent now holds.

- Every join must prove it holds the private half of the key it presents: the helper signs the workspace's auth origin, the invite code and the key's fingerprint, and the gateway checks the signature before it uses the code or reads a grant. Presenting another agent's public key therefore gains nothing. A copy of `wsvisit` installed before this is refused at its next join, with the code left usable, and is told where the current helper is; agents that have already joined are unaffected.

- `PATCH /_agent/grants/<id>` and `agent-access edit` add apps to and remove apps from an agent that has named apps, in place and with the same token. Removing its last app removes the agent. An agent with the whole workspace can only be removed, and nothing edits an agent into one.

- An invite's code is valid for twenty-four hours instead of fifteen minutes, and the instruction block names the day it expires. `GET /_agent/invites` and `agent-access invites` list the invites still waiting, each under an id of its own, and `DELETE /_agent/invites/<id>` and `agent-access cancel-invite` cancel one.

- The grant list names what the template's agent access can do (`operations`), so a client offers the new controls only where the workspace has them.

- The helper re-reads its access once before it refuses a command its stored access does not cover, so an owner's change takes effect without a new invite, and a request the workspace refuses afterwards is no longer reported as a revoked access.

- An agent with app access is no longer shown the whole workspace's skills and commits: `/_agent/skills` and `/_agent/changes` refuse it, and `wsvisit skills` and `wsvisit changes` say they are not available.
