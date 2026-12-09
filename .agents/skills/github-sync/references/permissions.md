# The GitHub permission requests

GitHub has two latchkey scopes and a request carries one, so enabling sync is
two requests. Send each as the **only** command in its tool call, back to back,
without waiting for the first verdict. The `connect-external-service` skill
holds the general permission-request mechanics.

## Contents

- The two requests
- Why each permission is needed
- After the grants

## The two requests

First call, on its own:

```bash
latchkey curl -XPOST http://latchkey-self.invalid/permission-requests \
  -H 'Content-Type: application/json' -H 'X-Latchkey-Device: *' \
  -d '{"agent_id": "'"${MINDS_CHAT_ID:-$MNGR_AGENT_ID}"'", "type": "predefined", "payload": {"scope": "github-git", "permissions": ["github-git-read", "github-git-write"]}, "rationale": "GitHub sync: push this workspace'"'"'s branches to your private sync repo."}'
```

Then the second call, on its own:

```bash
latchkey curl -XPOST http://latchkey-self.invalid/permission-requests \
  -H 'Content-Type: application/json' -H 'X-Latchkey-Device: *' \
  -d '{"agent_id": "'"${MINDS_CHAT_ID:-$MNGR_AGENT_ID}"'", "type": "predefined", "payload": {"scope": "github-rest-api", "permissions": ["github-read-user", "github-read-repos", "github-write-all"]}, "rationale": "GitHub sync: create the private sync repo (needs github-write-all), confirm which GitHub account it lands under (github-read-user), and verify it stays private (github-read-repos)."}'
```

## Why each permission is needed

This exact set is what the flow needs. Do not trim it, or the user gets asked
again mid-flow:

- `github-write-all`: repo creation (`POST /user/repos`). The narrower
  `github-write-repos` covers only existing-repo (`/repos/{owner}/{repo}`)
  paths and is **not** enough to create a repo. It also covers the optional
  repo deletion on disable.
- `github-read-repos`: the recurring private-visibility check
  (`GET /repos/{owner}/{repo}`), which the service repeats forever.
- `github-read-user`: `GET /user`, to name the account the repo will be created
  under, and the one legitimate "did the grants land?" probe (below).
- `github-git-read` / `github-git-write`: clone, fetch and push.

## After the grants

**Wait for both approval system messages** ("Your permission request for
GitHub (git) / (REST API) was granted..."): they are the signal to proceed.

**A rejected API call is not evidence that a grant is missing.**
`{"error": "Error: Request not permitted by the user."}` means *that endpoint*
is outside the granted permissions, not that the approval failed to arrive. To
sanity-check after the grant messages, the only probe to use is:

```bash
latchkey curl -s https://api.github.com/user
```

Never re-ask for a permission you were told was granted; check *which
endpoint* you called instead.
