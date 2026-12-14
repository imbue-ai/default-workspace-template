- `update-self` now fetches from the template upstream through a `fetch-upstream` subcommand (used in Steps 2, 3a, and the worker's Step 1) that falls back to a sanitized copy of global git config without the latchkey gateway rewrite when a public fetch fails, and fails the step before `resolve-target` rather than reporting the pinned release tag as missing upstream.

- `update-self` apply (`uv tool install`, `uv sync`, `fetch_mngr_assets.sh`, and user-package sync/relock) retries once with the latchkey gateway git rewrite stripped when a public GitHub fetch fails under an invalid GitHub credential.

- `resolve-target --local-tags` now notes in its missing-tag error that either the upstream fetch did not succeed or the release was not published.
