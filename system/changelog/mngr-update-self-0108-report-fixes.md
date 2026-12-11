- The root guard `test_every_convention_doc_the_scope_file_names_exists` checks a convention doc that links into the gitignored `system/vendor/mngr-assets/` (`docs/system/style_guide.md`) against the paths `fetch_mngr_assets.sh` fetches, so it no longer fails in a checkout that never ran the fetch.

- The `workspace-ui` and `workspace-voice` libraries' tests, like every frontend's, run their workers with `--no-experimental-webstorage` (`VITEST_NODE_FLAGS` in `workspace_ui/src/testing/nodeFlags.ts`), so they pass on Node 25 and later.
