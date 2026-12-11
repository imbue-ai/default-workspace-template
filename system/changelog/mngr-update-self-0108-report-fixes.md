- The root guard `test_every_convention_doc_the_scope_file_names_exists` checks a convention doc that links into the gitignored `system/vendor/mngr-assets/` (`docs/system/style_guide.md`) against the paths `fetch_mngr_assets.sh` fetches, so it no longer fails in a checkout that never ran the fetch.

- The `workspace-ui` and `workspace-voice` libraries' tests, like every frontend's, run their workers with `--no-experimental-webstorage` (`VITEST_NODE_FLAGS` in `workspace_ui/src/testing/nodeFlags.ts`), so they pass on Node 25 and later.

- New `app-manifest ensure-frontends`: keeps an npm install that matches the lockfile, hard-links a worktree's from the checkout it was made from when that one matches (vite's caches left out), otherwise runs `npm ci`, and runs `npm run build` only when a bundle's `postbuild` stamp, or an uncommitted change, says it is stale. `select-tests` prints it in place of its `npm ci` and `npm run build` lines.
